"""Family health graph: people, kinship edges, conditions and visit records as one small graph.

Nodes: person / condition / record. Edges: parent_of, spouse_of, has_condition, has_record.
The graph is stored in SQLite (members, relations, conditions, records) and rendered by the web
page as a generation-layered family tree with condition tags.
"""
from .. import storage
from ..knowledge.family_risk import classify


def members():
    out = storage.rows("SELECT * FROM members ORDER BY is_child DESC, birth_date")
    for m in out:
        m["age_months"] = storage.age_months(m["birth_date"])
        m["age_label"] = storage.age_label(m["age_months"])
    return out


def member(mid: int):
    m = storage.row("SELECT * FROM members WHERE id=?", (mid,))
    if m:
        m["age_months"] = storage.age_months(m["birth_date"])
        m["age_label"] = storage.age_label(m["age_months"])
        m["conditions"] = storage.rows("SELECT * FROM conditions WHERE member_id=? ORDER BY created_at", (mid,))
    return m


def add_member(name, relation, sex=None, birth_date=None, is_child=False, parent_ids=(), spouse_id=None, notes=None):
    mid = storage.execute(
        "INSERT INTO members(name, relation, sex, birth_date, is_child, notes, created_at) VALUES(?,?,?,?,?,?,?)",
        (name, relation, sex, birth_date or None, int(bool(is_child)), notes, storage.now()))
    for p in parent_ids or ():
        storage.execute("INSERT INTO relations(from_id, to_id, type) VALUES(?,?,?)", (int(p), mid, "parent"))
    if spouse_id:
        storage.execute("INSERT INTO relations(from_id, to_id, type) VALUES(?,?,?)", (int(spouse_id), mid, "spouse"))
    return mid


def add_condition(member_id, name, category="chronic", onset=None, status="active", note=None, source="user"):
    return storage.execute(
        "INSERT INTO conditions(member_id, name, category, onset, status, source, note, created_at) VALUES(?,?,?,?,?,?,?,?)",
        (member_id, name, category, onset, status, source, note, storage.now()))


def _parents(mid, rels):
    return [r["from_id"] for r in rels if r["type"] == "parent" and r["to_id"] == mid]


def _children(mid, rels):
    return [r["to_id"] for r in rels if r["type"] == "parent" and r["from_id"] == mid]


def kinship(child_id: int):
    """Relatives of one child with their degree: 1 = parents/siblings, 2 = grandparents/aunts/uncles."""
    rels = storage.rows("SELECT * FROM relations")
    out = {}
    parents = _parents(child_id, rels)
    for p in parents:
        out[p] = 1
        for gp in _parents(p, rels):
            out.setdefault(gp, 2)
            for aunt in _children(gp, rels):
                if aunt not in parents:
                    out.setdefault(aunt, 2)
        for sib in _children(p, rels):
            if sib != child_id:
                out.setdefault(sib, 1)
    return out


def family_history(child_id: int) -> dict:
    """Relatives' conditions worth telling the doctor, plus the child's own history and allergies."""
    names = {m["id"]: m for m in members()}
    lines, notable = [], []
    for rid, degree in sorted(kinship(child_id).items(), key=lambda kv: kv[1]):
        conds = storage.rows("SELECT * FROM conditions WHERE member_id=?", (rid,))
        for c in conds:
            group, why = classify(c["name"])
            item = {"relative": names[rid]["name"], "relation": names[rid]["relation"], "degree": degree,
                    "condition": c["name"], "status": c["status"], "group": group, "why": why}
            lines.append(item)
            if group:
                notable.append(item)
    own = storage.rows("SELECT * FROM conditions WHERE member_id=?", (child_id,))
    return {
        "relatives": lines,
        "tell_doctor": notable,
        "own_history": [c for c in own if c["category"] != "allergy"],
        "allergies": [c for c in own if c["category"] == "allergy"],
    }


def graph() -> dict:
    """Nodes with generation levels for the family-tree view, plus condition and record counts."""
    ms = members()
    rels = storage.rows("SELECT * FROM relations")
    gen = {}

    def depth(mid, seen=()):
        if mid in gen:
            return gen[mid]
        ps = [p for p in _parents(mid, rels) if p not in seen]
        gen[mid] = 0 if not ps else 1 + max(depth(p, seen + (mid,)) for p in ps)
        return gen[mid]

    for m in ms:
        depth(m["id"])
    # spouses share a generation (pull the shallower one down)
    for r in rels:
        if r["type"] == "spouse":
            g = max(gen.get(r["from_id"], 0), gen.get(r["to_id"], 0))
            gen[r["from_id"]] = gen[r["to_id"]] = g
    conds = storage.rows("SELECT * FROM conditions")
    recs = storage.rows("SELECT member_id, COUNT(*) AS n FROM records GROUP BY member_id")
    nrec = {r["member_id"]: r["n"] for r in recs}
    nodes = []
    for m in ms:
        mc = [c for c in conds if c["member_id"] == m["id"]]
        nodes.append({"id": m["id"], "name": m["name"], "relation": m["relation"], "sex": m["sex"],
                      "age_label": m["age_label"], "is_child": bool(m["is_child"]), "generation": gen.get(m["id"], 0),
                      "conditions": [{"id": c["id"], "name": c["name"], "category": c["category"],
                                      "status": c["status"], "notable": classify(c["name"])[0]} for c in mc],
                      "records": nrec.get(m["id"], 0)})
    edges = [{"from": r["from_id"], "to": r["to_id"], "type": r["type"]} for r in rels]
    return {"nodes": nodes, "edges": edges}
