"""The API speaks English outside its translation tables; plan names are translated by the client from the code."""
import re

from app.api.core.offer_catalog import get_all_offers


def test_offer_names_are_english_fallbacks():
    names = {offer.name for offer in get_all_offers()}
    assert names == {"Starter", "Standard", "Business", "Large business"}
    assert not any(re.search(r"[Ѐ-ӿ]", name) for name in names)
