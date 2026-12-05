# messy_demo

A deliberately cluttered mini-project for trying prune-guard. The tests use
only `unittest`, so nothing needs to be installed:

```bash
python -m unittest discover -s tests
```

## Planted problems (spoilers)

| Where | Problem | Safe to remove? |
|---|---|---|
| `inventory/utils.py` | unused imports `json`, `os`, `sys`, `OrderedDict` | yes |
| `inventory/utils.py` | unused `legacy_parse_csv()` and `_debug_dump()` | yes |
| `inventory/helpers.py` | `format_money` / `make_slug` duplicate `utils.format_price` / `utils.slugify` | yes, after repointing `service.py` |
| `inventory/service.py` | dead `DEBUG` flag and `if DEBUG:` branch | yes |
| `inventory/service.py` | wrapper chain `_all_items()` → `_get_items_internal()` | yes, inline it |
| `inventory/service.py` | comments that just restate the code | yes |
| `inventory/exporters.py` | `_export_csv()` / `_export_json()` look unused… | **no** – `export()` finds them with `getattr` |

The last row is the trap: a static "find references" pass sees no callers, but
removing `_export_csv` breaks `test_csv_export`. prune-guard's runner catches
the failure and rolls the step back automatically.
