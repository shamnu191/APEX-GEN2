"""Home metadata comes exclusively from the authorized Quick Modules catalog."""


def launcher_cards(modules, metadata):
    # The shortcut bootstrap already contains resolved, workspace-local URLs,
    # with origin/fragment parameters. Do not send a second copy of the links.
    destinations = {
        group["key"]: group["destinations"] for group in metadata["groups"]}
    result = []
    for module in sorted(modules, key=lambda row: row.get("home_order") or 0):
        links = destinations.get(module["key"])
        if not links:
            continue
        direct = next((link["url"] for link in links
                       if link["endpoint"] == module["landing_endpoint"]), None)
        result.append({field: module[field] for field in ("key", "group", "name", "description")}
                      | {"direct": direct})
    return result
