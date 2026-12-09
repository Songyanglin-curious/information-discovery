from .contracts import ContractError


def tree(entries):
    if not isinstance(entries, list) or any(
        not isinstance(entry, dict)
        or type(entry.get("code")) not in {int, str}
        or not isinstance(entry.get("name"), str)
        or type(entry.get("parent")) not in {type(None), int, str}
        for entry in entries
    ):
        raise ContractError("目录响应需要整数或字符串编码、字符串名称及有效的父级编码")
    nodes = {entry["code"]: {**entry, "children": []} for entry in entries}
    if len(nodes) != len(entries):
        raise ContractError("目录存在重复编码")
    roots = []
    for code, node in nodes.items():
        parent = node.get("parent")
        if parent is None:
            roots.append(node)
            continue
        visited = {code}
        ancestor = parent
        while ancestor is not None:
            if ancestor in visited or ancestor not in nodes:
                raise ContractError("目录父子关系无效")
            visited.add(ancestor)
            ancestor = nodes[ancestor].get("parent")
        nodes[parent]["children"].append(node)
    return roots


def diff(before, after):
    old = {row["code"]: row for row in before}
    new = {row["code"]: row for row in after}
    return {
        "added": [row for code, row in new.items() if code not in old],
        "removed": [row for code, row in old.items() if code not in new],
        "changed": [{"before": old[code], "after": row}
                    for code, row in new.items() if code in old and old[code] != row],
    }
