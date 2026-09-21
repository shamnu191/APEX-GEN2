from __future__ import annotations

"""Authoritative visual geometry for the MW warehouse sketch.

This module contains visual-only coordinates.  It never creates operational
Location/Inventory data.  Rack existence, bay numbers and Levels continue to
come from the active Location Master geometry supplied by routes.py.
"""

import re
from dataclasses import dataclass

MW_LAYOUT_PROFILE = "mw-sketch-20260912-v2-mirror-x"
MW_FLOOR_WIDTH = 72.0
MW_FLOOR_DEPTH = 52.0
MW_RACK_CROSS_DEPTH = 1.75
MW_NOMINAL_BAY_PITCH = 3.15
MW_PAIRED_FACE_SPACING = 1.92
MW_K_INNER_X = -34.0
MW_K_OUTER_X = 34.0
MW_K_Z = 23.4
_RACK_RE = re.compile(r"^([A-Z]+?)(\d+)$")


@dataclass(frozen=True)
class SketchRow:
    key: str
    faces: tuple[str, ...]
    z: float
    inner_x: float
    outer_x: float

    @property
    def direction(self) -> int:
        return 1 if self.outer_x >= self.inner_x else -1

    @property
    def length(self) -> float:
        return abs(self.outer_x - self.inner_x)


# The uploaded drawing is viewed with Main/Small Gate at the FRONT (negative Z)
# and the two Exit markers at the BACK (positive Z).  The central vertical gap in
# the sketch becomes the main cross-aisle around X=0.
#
# Each paired rack face is a distinct physical structure.  The previous v1
# profile placed both letters at the same Z coordinate, which made B/D/F/H (and
# the other rear faces) visually disappear inside their neighbor.  v2 keeps the
# same authoritative sketch row centers while separating the two faces by a small
# back-to-back spacing.
#
# K is special: it is the single continuous final rack along the back line.  Its
# active K01..Knn operational bays are distributed along the full physical span;
# it is deliberately not paired with L.  Existing L-T faces remain available on
# the right-side geometry without changing Location Master data.
MW_SKETCH_ROWS: tuple[SketchRow, ...] = (
    SketchRow("LEFT_FRONT_SHORT", ("A", "B"), -12.2, -2.8, -22.4),
    SketchRow("LEFT_LOWER",       ("C", "D"),  -5.6, -2.8, -34.0),
    SketchRow("LEFT_MIDDLE",      ("E", "F"),   2.4, -2.8, -34.0),
    SketchRow("LEFT_UPPER",       ("G", "H"),  10.2, -2.8, -34.0),
    SketchRow("LEFT_BACK",        ("I", "J"),  17.6, -2.8, -34.0),
    # K is the ONLY standalone rack row on this side.  The old RIGHT_TOP_L
    # row put L by itself directly in the post-K pathway.  From L onward the
    # physical rack families are always assigned to paired row definitions.
    # The final T/U row reserves the opposite paired slot for a future active U
    # family without inventing any Location Master rack when U does not exist.
    SketchRow("RIGHT_BACK",        ("L", "M"),  17.6,  4.2,  34.0),
    SketchRow("RIGHT_UPPER",       ("N", "O"),  10.2,  4.2,  34.0),
    SketchRow("RIGHT_MIDDLE",      ("P", "Q"),   2.4,  4.2,  34.0),
    SketchRow("RIGHT_LOWER",       ("R", "S"),  -5.6,  4.2,  34.0),
    SketchRow("RIGHT_FRONT",       ("T", "U"), -12.2,  4.2,  34.0),
)
MW_K_ROW = SketchRow("BACK_FINAL_K", ("K",), MW_K_Z, MW_K_INNER_X, MW_K_OUTER_X)


def _mirror_row_x(row: SketchRow) -> SketchRow:
    return SketchRow(row.key, row.faces, row.z, -row.inner_x, -row.outer_x)


# Horizontally mirror the COMPLETE current MW layout as one consistent spatial
# transform. This preserves all row spacing, lengths, and relative positions
# while swapping what was previously on the LEFT to the RIGHT and vice versa.
MW_SKETCH_ROWS = tuple(_mirror_row_x(row) for row in MW_SKETCH_ROWS)
MW_K_ROW = _mirror_row_x(MW_K_ROW)

_FACE_TO_ROW = {face: row for row in MW_SKETCH_ROWS for face in row.faces}
_FACE_TO_ROW["K"] = MW_K_ROW


def _profile_settings(**extra) -> dict:
    return {"layout_profile": MW_LAYOUT_PROFILE, **extra}


def layout_has_profile(layout: dict | None) -> bool:
    if not layout:
        return False
    for row in layout.get("objects") or []:
        settings = row.get("settings") if isinstance(row, dict) else None
        if isinstance(settings, dict) and settings.get("layout_profile") == MW_LAYOUT_PROFILE:
            return True
    return False


def _rack_number(rack_code: str, fallback_index: int) -> int:
    match = _RACK_RE.fullmatch(str(rack_code or "").strip().upper())
    if match:
        try:
            return max(1, int(match.group(2)))
        except ValueError:
            pass
    return max(1, fallback_index + 1)


def _row_rack_objects(geometry: dict, rack_height: float) -> list[dict]:
    racks_by_face = geometry.get("racks_by_face") or {}
    objects: list[dict] = []
    display_order = 0

    def add_row(row: SketchRow, *, continuous: bool = False) -> None:
        nonlocal display_order
        row_codes: dict[str, list[str]] = {
            face: list(racks_by_face.get(face) or [])
            for face in row.faces
        }
        max_number = 1
        for codes in row_codes.values():
            for index, code in enumerate(codes):
                max_number = max(max_number, _rack_number(code, index))

        # Fit every currently active numeric bay onto its physical row.  No bay
        # maximum is hardcoded; a later A11 or K31 therefore resolves by its real
        # numeric suffix instead of requiring a second slot-mapping system.
        pitch = min(MW_NOMINAL_BAY_PITCH, row.length / max(1, max_number))
        # Normal rack groups retain a tiny bay gap. K deliberately uses the full
        # pitch so adjacent K bay frames visually join into one continuous rack.
        bay_length = max(1.25, pitch if continuous else pitch * .92)

        face_count = len(row.faces)
        for face_index, face in enumerate(row.faces):
            side = 1 if face_index == 0 else -1
            pair_offset = 0.0
            if face_count > 1:
                # On the mirrored physical post-K side, every paired face must
                # read alphabetically from the back of the warehouse toward the
                # front: M -> N, O -> P, Q -> R and S -> T.  Limiting this
                # reversal to only some rows leaves R before Q or T before S.
                if row.key.startswith("RIGHT_"):
                    pair_offset = ((face_count - 1) / 2 - face_index) * MW_PAIRED_FACE_SPACING
                else:
                    pair_offset = (face_index - (face_count - 1) / 2) * MW_PAIRED_FACE_SPACING
            rack_z = row.z + pair_offset
            for fallback_index, rack_code in enumerate(row_codes.get(face) or []):
                bay_number = _rack_number(rack_code, fallback_index)
                x = row.inner_x + row.direction * ((bay_number - .5) * pitch)
                low, high = sorted((row.inner_x, row.outer_x))
                x = min(high - bay_length / 2, max(low + bay_length / 2, x))
                objects.append({
                    "id": None,
                    "type": "RACK",
                    "key": f"RACK:{rack_code}",
                    "rack_code": rack_code,
                    "x": round(x, 4),
                    "y": 0.0,
                    "z": round(rack_z, 4),
                    "rotation_y": 90.0,
                    "width": MW_RACK_CROSS_DEPTH,
                    "depth": round(bay_length, 4),
                    "height": rack_height,
                    "label": rack_code,
                    "settings": _profile_settings(
                        face=face,
                        row_key=row.key,
                        bay_number=bay_number,
                        default_side=side,
                        default_x=round(x, 4),
                        default_z=round(rack_z, 4),
                        default_rotation=90,
                        row_inner_x=row.inner_x,
                        row_outer_x=row.outer_x,
                        paired_face=face_count > 1,
                        continuous_row=continuous,
                        continuous_row_key="K" if continuous else None,
                    ),
                    "active": True,
                    "display_order": display_order,
                })
                display_order += 1

    for row in MW_SKETCH_ROWS:
        add_row(row)

    # K is one single physical back rack, not a K/L pair. Its individual active
    # bay/level IDs remain independently clickable/searchable.
    add_row(MW_K_ROW, continuous=True)

    # If a future/current Location Master face is not part of the traced sketch
    # rows, keep it operationally visible in a compact back extension lane rather
    # than dropping real locations or reviving the old mirrored layout.
    unknown_faces = [face for face in (geometry.get("faces") or []) if face not in _FACE_TO_ROW]
    if unknown_faces:
        extension_z = 20.8
        extension_left, extension_right = 6.0, 34.0
        extension_length = extension_right - extension_left
        face_count = max(1, len(unknown_faces))
        face_span = extension_length / face_count
        for face_index, face in enumerate(unknown_faces):
            codes = list(racks_by_face.get(face) or [])
            max_number = max([_rack_number(code, idx) for idx, code in enumerate(codes)] or [1])
            pitch = min(2.6, max(1.25, face_span / max_number))
            for fallback_index, rack_code in enumerate(codes):
                bay_number = _rack_number(rack_code, fallback_index)
                start = extension_left + face_index * face_span
                x = min(extension_right - pitch / 2, start + (bay_number - .5) * pitch)
                objects.append({
                    "id": None, "type": "RACK", "key": f"RACK:{rack_code}", "rack_code": rack_code,
                    "x": round(x, 4), "y": 0.0, "z": extension_z, "rotation_y": 90.0,
                    "width": MW_RACK_CROSS_DEPTH, "depth": round(max(1.2, pitch * .9), 4),
                    "height": rack_height, "label": rack_code,
                    "settings": _profile_settings(
                        face=face, row_key="FUTURE_EXTENSION", bay_number=bay_number,
                        default_side=1 if face_index % 2 == 0 else -1,
                        default_x=round(x, 4), default_z=extension_z, default_rotation=90,
                        future_extension=True,
                    ),
                    "active": True, "display_order": display_order,
                })
                display_order += 1

    return objects


def _structure_objects(rack_height: float) -> list[dict]:
    wall_h = max(11.0, rack_height + 3.5)
    t = .18
    front_z = -MW_FLOOR_DEPTH / 2
    back_z = MW_FLOOR_DEPTH / 2
    left_x = -MW_FLOOR_WIDTH / 2
    right_x = MW_FLOOR_WIDTH / 2

    def wall(key: str, x: float, z: float, width: float, depth: float, role: str, order: int) -> dict:
        return {
            "id": None, "type": "WALL", "key": key, "x": x, "y": wall_h / 2, "z": z,
            "rotation_y": 0.0, "width": width, "depth": depth, "height": wall_h,
            "label": role.title() + " Wall", "settings": _profile_settings(role=role),
            "active": True, "display_order": order,
        }

    objects = [
        wall("WALL:MW:FRONT", 0.0, front_z, MW_FLOOR_WIDTH, t, "front", 900),
        wall("WALL:MW:BACK", 0.0, back_z, MW_FLOOR_WIDTH, t, "back", 901),
        wall("WALL:MW:LEFT", left_x, 0.0, t, MW_FLOOR_DEPTH, "left", 902),
        wall("WALL:MW:RIGHT", right_x, 0.0, t, MW_FLOOR_DEPTH, "right", 903),
        {
            "id": None, "type": "OFFICE", "key": "OFFICE:MW:OFFICE",
            "x": 29.5, "y": 2.35, "z": -15.3, "rotation_y": 0.0,
            "width": 12.0, "depth": 8.8, "height": 4.7, "label": "Office",
            "settings": _profile_settings(door_side="Left", structural_role="office"),
            "active": True, "display_order": 910,
        },
        {
            "id": None, "type": "OFFICE", "key": "OFFICE:MW:WASHROOM",
            "x": 29.5, "y": 1.9, "z": -22.5, "rotation_y": 0.0,
            "width": 12.0, "depth": 5.0, "height": 3.8, "label": "Washroom",
            "settings": _profile_settings(door_side="Left", structural_role="washroom"),
            "active": True, "display_order": 911,
        },
        {
            "id": None, "type": "DOOR", "key": "DOOR:MW:SMALL_GATE",
            "x": 7.0, "y": 1.7, "z": front_z + .03, "rotation_y": 0.0,
            "width": 2.8, "depth": .32, "height": 3.4, "label": "Small Gate",
            "settings": _profile_settings(structural_role="small_gate"),
            "active": True, "display_order": 920,
        },
        {
            "id": None, "type": "LOADING_DOOR", "key": "DOOR:MW:MAIN_GATE",
            "x": -14.0, "y": 2.25, "z": front_z + .03, "rotation_y": 0.0,
            "width": 11.0, "depth": .34, "height": 4.5, "label": "Main Gate",
            "settings": _profile_settings(structural_role="main_gate"),
            "active": True, "display_order": 921,
        },
        {
            "id": None, "type": "DOOR", "key": "DOOR:MW:EXIT_LEFT",
            "x": 19.2, "y": 1.9, "z": back_z - .03, "rotation_y": 0.0,
            "width": 7.0, "depth": .32, "height": 3.8, "label": "Exit",
            "settings": _profile_settings(structural_role="exit", exit_index=1),
            "active": True, "display_order": 922,
        },
        {
            "id": None, "type": "DOOR", "key": "DOOR:MW:EXIT_RIGHT",
            "x": -13.2, "y": 1.9, "z": back_z - .03, "rotation_y": 0.0,
            "width": 7.0, "depth": .32, "height": 3.8, "label": "Exit",
            "settings": _profile_settings(structural_role="exit", exit_index=2),
            "active": True, "display_order": 923,
        },
        {
            "id": None, "type": "ZONE", "key": "ZONE:MW:DAMAGE_AREA",
            "x": -28.0, "y": 0.0, "z": -18.6, "rotation_y": 0.0,
            "width": 12.5, "depth": 12.6, "height": .1, "label": "Damage Area",
            "settings": _profile_settings(zone_type="Damage Area", label_visible=True, structural_role="damage_area"),
            "active": True, "display_order": 930,
        },
    ]
    return objects


def build_mw_sketch_layout(geometry: dict) -> dict:
    level_count = max(1, int(geometry.get("level_count") or 1))
    rack_height = max(7.5, level_count * 1.45 + 1.35)
    objects = _row_rack_objects(geometry, rack_height) + _structure_objects(rack_height)
    return {
        "id": None,
        "main_location": "MW",
        "status": "DEFAULT",
        "version_no": 0,
        "floor_width": MW_FLOOR_WIDTH,
        "floor_depth": MW_FLOOR_DEPTH,
        "objects": objects,
        "layout_profile": MW_LAYOUT_PROFILE,
    }
