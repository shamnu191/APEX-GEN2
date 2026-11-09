"""Named aisle geometry and safety rules. Stock registration occurs only on authorized Save/Publish."""
from __future__ import annotations
import copy
import math

AISLE_CATEGORIES = ("NORMAL", "EMERGENCY_ACCESS", "TEMPORARY_STORAGE_DESIGNATION")
BLOCKING_TYPES = {"RACK", "WALL", "COLUMN", "OFFICE", "DOOR", "LOADING_DOOR"}
MARGIN = 0.22


def is_aisle(row):
    return row.get("type") == "ZONE" and (row.get("settings") or {}).get("zone_kind") == "AISLE"


def corners(row, padding=0.0):
    angle = math.radians(float(row.get("rotation_y") or 0))
    c, s = math.cos(angle), math.sin(angle)
    x, z = float(row.get("x") or 0), float(row.get("z") or 0)
    w, d = float(row.get("width") or 0) / 2 + padding, float(row.get("depth") or 0) / 2 + padding
    return [(x + a*c + b*s, z - a*s + b*c) for a, b in ((-w,-d),(w,-d),(w,d),(-w,d))]


def dot(point, axis):
    return point[0]*axis[0] + point[1]*axis[1]


def project(row, axis):
    values = [dot(p, axis) for p in corners(row)]
    return min(values), max(values)


def intersects(a, b, padding=0.0):
    """Separating-axis test for two ground-plane oriented rectangles."""
    aa, bb = corners(a, padding), corners(b)
    for points in (aa, bb):
        for i in (0, 1):
            p, q = points[i], points[i+1]
            axis = (-(q[1]-p[1]), q[0]-p[0])
            va, vb = [dot(p,axis) for p in aa], [dot(p,axis) for p in bb]
            if max(va) <= min(vb)+1e-7 or max(vb) <= min(va)+1e-7:
                return False
    return True


def obstacle(row):
    settings = row.get("settings") or {}
    return row.get("type") in BLOCKING_TYPES or is_aisle(row) or settings.get("structural_role") in {"damage_area", "holding_area"}


def inside_floor(row, width, depth):
    return all(abs(x) <= width/2-.05 and abs(z) <= depth/2-.05 for x,z in corners(row))


def clear_rectangle(row, objects, width, depth, ignore=()):
    if not inside_floor(row, width, depth):
        return False
    for other in objects:
        if not other.get("active", True) or other.get("key") in ignore or not obstacle(other):
            continue
        # Keep a visual clearance around doors, rather than suggesting storage.
        padding = 1.0 if other.get("type") in {"DOOR", "LOADING_DOOR"} else .08
        if intersects(row, other, padding):
            return False
    return True


def _axis(row):
    a = -math.radians(float(row.get("rotation_y") or 0))
    if float(row.get("depth") or 0) > float(row.get("width") or 0):
        a += math.pi/2
    a %= math.pi
    return (math.cos(a), math.sin(a))


def rack_groups(objects):
    """Contiguous, parallel saved bay footprints form physical rows."""
    groups = []
    racks = [r for r in objects if r.get("type") == "RACK" and r.get("active", True)]
    for rack in sorted(racks, key=lambda r: str(r.get("key"))):
        axis = _axis(rack); normal=(-axis[1],axis[0]); cross=dot((rack["x"],rack["z"]),normal)
        found = None
        for group in groups:
            if dot(group["axis"],axis) > .9999 and abs(group["cross"]-cross) <= .16:
                found = group; break
        if found is None:
            found={"axis":axis,"cross":cross,"rows":[]}; groups.append(found)
        found["rows"].append(rack)
    result=[]
    for group in groups:
        axis=group["axis"]; ordered=sorted(group["rows"],key=lambda r: project(r,axis)[0]); segments=[]
        for rack in ordered:
            if not segments or project(rack,axis)[0] > max(project(r,axis)[1] for r in segments[-1]) + .6:
                segments.append([])
            segments[-1].append(rack)
        for rows in segments:
            result.append({"axis":axis,"rows":rows})
    return result


def _gap(a, b):
    axis=a["axis"]
    if dot(axis,b["axis"]) < .9999:
        return None
    normal=(-axis[1],axis[0])
    def bounds(group, vec):
        vals=[project(r,vec) for r in group["rows"]]
        return min(v[0] for v in vals), max(v[1] for v in vals)
    ax,bx=bounds(a,axis),bounds(b,axis); an,bn=bounds(a,normal),bounds(b,normal)
    if an[0] > bn[0]:
        a,b,an,bn=b,a,bn,an
    start,end=max(ax[0],bx[0])+MARGIN,min(ax[1],bx[1])-MARGIN
    near,far=an[1]+MARGIN,bn[0]-MARGIN
    if end-start < 1.0 or far-near < .6:
        return None
    x,z=(start+end)/2,(near+far)/2
    return {"type":"ZONE","x":round(x*axis[0]+z*normal[0],4),"y":0,"z":round(x*axis[1]+z*normal[1],4),
            "rotation_y":round(math.degrees(math.atan2(-axis[1],axis[0]))%360,4),
            "width":round(end-start,4),"depth":round(far-near,4),"height":.1,"active":True,
            "settings":{"zone_kind":"AISLE","category":"NORMAL","storage_enabled":False,
                        "between_racks":[[r["key"] for r in a["rows"]],[r["key"] for r in b["rows"]]]}}


def derive_aisle_gaps(layout):
    objects=layout.get("objects") or []; groups=rack_groups(objects); gaps=[]
    for i,a in enumerate(groups):
        for b in groups[i+1:]:
            gap=_gap(a,b)
            if not gap or sum(map(len,gap["settings"]["between_racks"])) > 128:
                continue
            if clear_rectangle(gap,objects,float(layout["floor_width"]),float(layout["floor_depth"])):
                labels=[]
                for group in gap["settings"]["between_racks"]:
                    rows=[r for r in objects if r.get("key") in group]
                    names=[str(r.get("rack_code") or r.get("label") or r["key"].removeprefix("RACK:")) for r in rows]
                    # Display defaults only; geometry never depends on letters.
                    labels.append(names[0] if len(names)==1 else f"{names[0]}–{names[-1]}")
                gap["label"]="Aisle-"+" / ".join(labels)
                gap["between_labels"]=labels
                gaps.append(gap)
    return gaps


def validate_aisle_objects(objects, floor_width, floor_depth):
    by_key={r["key"]:r for r in objects if r.get("active",True)}
    for row in objects:
        settings = row.get("settings") or {}
        if (row.get("active", True) and row.get("type") == "ZONE" and settings.get("virtual_management")
                and settings.get("structural_role") in {"damage_area", "holding_area"}):
            if not clear_rectangle(row, objects, floor_width, floor_depth, ignore=(row["key"],)):
                raise ValueError(f"Management area '{row.get('label') or row['key']}' overlaps a structure or leaves the floor.")
        if not is_aisle(row) or not row.get("active",True):
            continue
        settings=row.get("settings") or {}
        if not str(row.get("label") or "").strip():
            raise ValueError("Each aisle needs a display name.")
        if settings.get("category") not in AISLE_CATEGORIES:
            raise ValueError("Choose a supported aisle purpose.")
        if settings.get("storage_enabled") not in (True, False, None):
            raise ValueError("Stock allocation eligibility must be a boolean.")
        if settings.get("storage_enabled") is True and settings.get("category") != "TEMPORARY_STORAGE_DESIGNATION":
            raise ValueError("Normal and emergency access aisles cannot be used for stock allocation.")
        anchors=settings.get("between_racks")
        if not isinstance(anchors,list) or len(anchors)!=2 or any(not isinstance(g,list) or not g for g in anchors):
            raise ValueError("Select a saved gap between two rack rows for each aisle.")
        if sum(map(len,anchors))>128:
            raise ValueError("Too many rack anchors for one aisle.")
        if any(not isinstance(k,str) or k not in by_key or by_key[k].get("type")!="RACK" for g in anchors for k in g):
            raise ValueError("An aisle references a missing rack. Re-select its gap before saving.")
        groups=[]
        for keys in anchors:
            rows=[by_key[k] for k in keys]; groups.append({"axis":_axis(rows[0]),"rows":rows})
            if any(dot(_axis(r),groups[-1]["axis"])<.9999 for r in rows):
                raise ValueError("Aisle rack anchors must remain parallel.")
        gap=_gap(*groups)
        if gap is None:
            raise ValueError("The saved rack gap no longer has usable aisle clearance.")
        # Every corner must remain in the actual current gap, not a stale label.
        a=math.radians(float(gap["rotation_y"])); u=(math.cos(a),-math.sin(a)); v=(math.sin(a),math.cos(a))
        for point in corners(row):
            local=(point[0]-gap["x"],point[1]-gap["z"])
            if abs(dot(local,u))>gap["width"]/2+.015 or abs(dot(local,v))>gap["depth"]/2+.015:
                raise ValueError(f"Aisle '{row['label']}' must stay inside its saved rack gap.")
        if not clear_rectangle(row,objects,floor_width,floor_depth,ignore=(row["key"],)):
            raise ValueError(f"Aisle '{row['label']}' overlaps a structure/aisle or leaves the floor.")


def management_layout(layout):
    """Add paired visual management areas without moving any rack/Location.

    Retain already configured safe pairs. For the MW default, prefer its existing
    right-hand Damage footprint. If there is no clear space, expose accessible
    toolbar actions and an explicit layout warning instead of overlapping racks.
    """
    result=copy.deepcopy(layout); objects=result.setdefault("objects",[])
    damage=next((r for r in objects if (r.get("settings") or {}).get("structural_role")=="damage_area"),None)
    holding=next((r for r in objects if (r.get("settings") or {}).get("structural_role")=="holding_area"),None)
    if damage and holding:
        return result
    width,depth=float(result["floor_width"]),float(result["floor_depth"])
    old_key=damage.get("key") if damage else None
    base=[r for r in objects if r.get("key")!=old_key]
    candidates=[]
    if damage:
        # Prefer the front/right part of the old visual damage footprint.
        for z in (damage["z"]-float(damage["depth"])/4,damage["z"],damage["z"]+float(damage["depth"])/4):
            candidates.append((damage["x"],z))
    # Negative X is the existing MW viewer's right when viewed from entrance.
    for x in (-width/2+6.8, width/2-6.8):
        for z in (-depth/2+4.5,depth/2-4.5,0): candidates.append((x,z))
    for w,d in ((5.6,5.5),(4.0,4.0),(2.8,3.0)):
        for x,z in candidates:
            pair=[]
            for index,role in enumerate(("damage_area","holding_area")):
                row={"id":None,"type":"ZONE","key":old_key if role=="damage_area" and old_key else f"ZONE:MANAGEMENT:{role.upper()}",
                     "x":round(x+(index-.5)*(w+.5),4),"y":0,"z":z,"rotation_y":0,"width":w,"depth":d,"height":.1,
                     "label":"Damage Area" if index==0 else "Holding Area","active":True,"display_order":800+index,
                     "settings":{"structural_role":role,"virtual_management":True,"label_visible":True}}
                pair.append(row)
            if all(clear_rectangle(r,base,width,depth) for r in pair):
                result["objects"]=base+pair; return result
    result["management_area_note"]="No unobstructed floor space for paired areas. Use the area buttons; configure clear visual space in Layout Designer. No racks were moved."
    return result
