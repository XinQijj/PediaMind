"""保险提示: general cards plus a checklist built from the family graph (no product advice)."""
from ..knowledge.insurance import CARDS, DISCLAIMER, checklist
from . import family


def advice(member_id: int) -> dict:
    child = family.member(int(member_id))
    if not child:
        raise KeyError("member not found")
    hist = family.family_history(int(member_id))
    return {"member": {"id": child["id"], "name": child["name"], "age_label": child["age_label"]},
            "cards": CARDS, "checklist": checklist(child, hist), "disclaimer": DISCLAIMER}
