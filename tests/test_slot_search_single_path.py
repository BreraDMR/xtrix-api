"""W92: one slot search. Public booking, CRM next_slot and the AI all go through
availability.collect_chain_slots (SCH review 19.11); the old standalone search must not come back."""
import importlib.util
import pathlib


def test_the_old_slot_search_module_is_gone():
    assert importlib.util.find_spec('app.api.core.slots') is None


def test_nothing_in_the_app_calls_the_old_search():
    root = pathlib.Path(__file__).resolve().parents[1]
    hits = [str(path.relative_to(root)) for folder in ('app', 'scripts', 'alembic') for path in (root / folder).rglob('*.py')
            if 'find_next_available_slot' in path.read_text(encoding='utf-8')]
    assert hits == []
