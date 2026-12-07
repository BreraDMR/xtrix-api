"""The salon's client tags (D2): read from the client cards, colours kept by the salon.

A tag is matched case-insensitively everywhere; a card keeps its own spelling. The name shown for a tag is the
spelling of the first card (by client id) that has it, or the colour row's when no card has it yet.
"""
from typing import Iterable, Optional

from sqlalchemy.orm import Session

from app.db.models.client_business_relation import ClientBusinessRelation
from app.db.models.client_tag import ClientTagColor


def card_tags(relation: ClientBusinessRelation) -> list[str]:
    return [str(tag) for tag in relation.tags] if isinstance(relation.tags, list) else []


def relations(db: Session, business_id: int, client_ids: Optional[Iterable[int]] = None):
    query = db.query(ClientBusinessRelation).filter(ClientBusinessRelation.business_id == business_id)
    if client_ids is not None:
        query = query.filter(ClientBusinessRelation.client_id.in_(list(client_ids)))
    return query.order_by(ClientBusinessRelation.client_id).all()


def colors(db: Session, business_id: int) -> dict[str, ClientTagColor]:
    return {row.name_key: row for row in db.query(ClientTagColor).filter(ClientTagColor.business_id == business_id)}


def summary(db: Session, business_id: int, visible: Optional[set[int]]) -> list[dict]:
    """Tags on the cards the user sees, with counts, plus coloured tags nobody has yet."""
    names: dict[str, str] = {}
    counts: dict[str, int] = {}
    for relation in relations(db, business_id, visible):
        # one count per card, the card's first spelling
        for key, spelling in {tag.casefold(): tag for tag in reversed(card_tags(relation))}.items():
            names.setdefault(key, spelling)
            counts[key] = counts.get(key, 0) + 1
    coloured = colors(db, business_id)
    for key, row in coloured.items():
        names.setdefault(key, row.name)
    return sorted(({"name": names[key], "color": coloured[key].color if key in coloured else None,
                    "clients": counts.get(key, 0)} for key in names), key=lambda item: item["name"].casefold())


def clients_with(db: Session, business_id: int, tag: str) -> set[int]:
    key = tag.casefold()
    return {relation.client_id for relation in relations(db, business_id)
            if any(item.casefold() == key for item in card_tags(relation))}


def edited(tags: list[str], add: Iterable[str] = (), remove: Iterable[str] = ()) -> list[str]:
    """The card's tags without `remove` and with `add` appended, keeping the card's spelling of what it has."""
    dropped = {item.casefold() for item in remove}
    result = [tag for tag in tags if tag.casefold() not in dropped]
    have = {tag.casefold() for tag in result}
    for item in add:
        if item.casefold() not in have:
            result.append(item)
            have.add(item.casefold())
    return result
