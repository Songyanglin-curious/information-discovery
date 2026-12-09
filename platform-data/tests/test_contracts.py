import unittest

from platform_data.contracts import ContractError, resolve_params


class CatalogContractTests(unittest.TestCase):
    def test_path_selects_correct_branch_and_bounds_use_resolved_integer(self):
        operation = {"parameters": {"category": {"type": "integer", "status": "verified",
                                                 "catalog": "categories", "minimum": 1}}}
        catalogs = {"categories": [
            {"code": 1, "name": "工程"},
            {"code": 2, "name": "产品"},
            {"code": 3, "name": "开发", "parent": 1},
            {"code": 4, "name": "开发", "parent": 2},
            {"code": 0, "name": "未分类"},
        ]}
        for value, code in [("工程/开发", 3), ("产品 / 开发", 4), (3, 3)]:
            with self.subTest(value=value):
                self.assertEqual(resolve_params(operation, {"category": value}, catalogs),
                                 {"category": code})
        for value in ("开发", "归档/开发", 9):
            with self.subTest(value=value):
                with self.assertRaisesRegex(ContractError, "无法唯一解析"):
                    resolve_params(operation, {"category": value}, catalogs)
        with self.assertRaisesRegex(ContractError, "低于最小值"):
            resolve_params(operation, {"category": "未分类"}, catalogs)
