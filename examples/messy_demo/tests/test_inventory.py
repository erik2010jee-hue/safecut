import json
import unittest

from inventory import InventoryService, Item
from inventory.exporters import export


def make_service() -> InventoryService:
    service = InventoryService()
    service.add(Item("B-2", "Blue Widget", 1250, 3))
    service.add(Item("A-1", "Anvil", 9999, 1))
    return service


class ServiceTests(unittest.TestCase):
    def test_items_are_sorted_by_sku(self):
        self.assertEqual([i.sku for i in make_service().items()], ["A-1", "B-2"])

    def test_total_value_cents(self):
        self.assertEqual(make_service().total_value_cents(), 1250 * 3 + 9999)

    def test_total_value_is_formatted(self):
        self.assertEqual(make_service().total_value(), "$137.49")

    def test_catalog_keys(self):
        self.assertEqual(make_service().catalog_keys(), ["anvil", "blue-widget"])

    def test_adding_same_sku_replaces_item(self):
        service = make_service()
        service.add(Item("A-1", "Anvil", 100, 2))
        self.assertEqual(service.total_value_cents(), 1250 * 3 + 200)


class ExportTests(unittest.TestCase):
    def test_csv_export(self):
        lines = export(make_service(), "csv").splitlines()
        self.assertEqual(lines[0], "sku,name,price,quantity")
        self.assertEqual(lines[1], "A-1,Anvil,$99.99,1")

    def test_json_export(self):
        rows = json.loads(export(make_service(), "json"))
        self.assertEqual(rows[1], {"sku": "B-2", "name": "Blue Widget", "price": "$12.50", "quantity": 3})

    def test_unknown_format_is_rejected(self):
        with self.assertRaises(ValueError):
            export(make_service(), "xml")


if __name__ == "__main__":
    unittest.main()
