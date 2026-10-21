"""Garde-fou du monolithe modulaire.

Un module ne peut importer d'un autre module que sa façade publique (`api`) ou
son contrat d'événements (`events`). Tout le reste (models, service, router…)
est privé : c'est ce qui permet d'extraire un module sans réécrire les autres.
"""

import ast
from pathlib import Path

MODULES_DIR = Path(__file__).resolve().parent.parent / "app" / "modules"
PUBLIC = {"api", "events"}
# Le registre assemble l'application : seul fichier autorisé à tout voir.
EXEMPT = {MODULES_DIR / "registry.py"}


def _cross_module_imports():
    for path in MODULES_DIR.rglob("*.py"):
        if path in EXEMPT:
            continue
        owner = path.relative_to(MODULES_DIR).parts[0]
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            targets = []
            if isinstance(node, ast.ImportFrom) and node.module:
                if node.module == "app.modules":
                    targets = [f"app.modules.{alias.name}" for alias in node.names]
                else:
                    targets = [f"{node.module}.{alias.name}" for alias in node.names]
            elif isinstance(node, ast.Import):
                targets = [alias.name for alias in node.names]
            for target in targets:
                parts = target.split(".")
                if parts[:2] != ["app", "modules"] or len(parts) < 3 or parts[2] == owner:
                    continue
                yield path.relative_to(MODULES_DIR), target, parts


def test_modules_only_use_public_interfaces():
    violations = [
        f"{path}: {target}"
        for path, target, parts in _cross_module_imports()
        if len(parts) < 4 or parts[3] not in PUBLIC
    ]
    assert not violations, "Imports inter-modules interdits :\n" + "\n".join(violations)


def test_no_cross_module_foreign_keys():
    from app.core.database import Base
    from app.modules.registry import import_models

    import_models()
    owners = {}
    for mapper in Base.registry.mappers:
        module = mapper.class_.__module__.split(".")[2]
        owners[mapper.local_table.name] = module
    violations = []
    for table in Base.metadata.sorted_tables:
        for fk in table.foreign_keys:
            if owners[table.name] != owners[fk.column.table.name]:
                violations.append(f"{table.name}.{fk.parent.name} -> {fk.column.table.name}")
    assert not violations, "Clés étrangères inter-modules :\n" + "\n".join(violations)
