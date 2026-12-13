from src.purchasing import invoice_parse as P
from src.purchasing.receipts import plan_receipts, store_of, supplier_group, journal_rows, doc_key


def test_store_and_group():
    assert store_of("https://keycrm.s3.de.io.cloud.ovh.net/storage/ab-cosm/uploads/2026-12-11/x.pdf") == "ab-cosm"
    assert store_of("https://renew.bitrix24.eu/pub/im.file.php?FILE_ID=1") == "renew"
    assert supplier_group({"items": []}, "usolab-ua") == "Usolab / as-cosm"
    assert supplier_group({"supplier": "ФОП КОВАЛЬЧУК В.М.", "items": []}) == "AG Skin"


def test_items_from_rows():
    rows = [["Замовлення покупця № ПР-1 от 01 декабря 2026 г."],
            ["№", "Артикул", "Товар", "Кількість", "Ціна", "Сума"],
            [1.0, "AG011", "AG SPF 50+ крем", 2.0, 1000.0, 2000.0],
            [2.0, "109", "подарунок", 1.0, 0.0, 0.0],
            ["Разом", "", "", "", "", 2000.0]]
    items = P.items_from_rows(rows)
    assert [(i["sku"], i["qty"], i["sum"]) for i in items] == [("AG011", 2.0, 2000.0), ("109", 1.0, 0.0)]


def test_plan_receipts_decant_pack_and_dedupe():
    doc = {"kind": "Рахунок на оплату", "number": "777", "date": "2026-12-12",
           "items": [{"sku": "UL056", "name": "Cream 250мл", "qty": 2, "sum": 6550},
                     {"sku": "UL057", "name": "Cream 50 мл", "qty": 1, "sum": 1107},
                     {"sku": "UL057", "name": "Cream 50 мл", "qty": 1, "sum": 1107},
                     {"sku": "UL999", "name": "інше", "qty": 3, "sum": 10}]}
    g = "Usolab / as-cosm"
    j = journal_rows(g, doc, "2026-12-12 12:00:00", doc_key(g, doc, "f.pdf"))
    mapping = {(g, "UL056"): {"code": "U-5", "mult": 250, "status": "так"},
               (g, "UL057"): {"code": "U-5-50", "mult": 1, "status": "так"},
               (g, "UL999"): {"code": "U-1", "mult": 1, "status": "перевірити"}}
    units = {"U-5": "мл", "U-5-50": "шт"}
    out = plan_receipts(j, mapping, set(), units)
    by = {o["code"]: o for o in out}
    assert set(by) == {"U-5", "U-5-50"}
    assert (by["U-5"]["qty"], by["U-5"]["vol"]) == (2, 250)
    assert (by["U-5-50"]["qty"], by["U-5-50"]["vol"]) == (2, "")
    assert by["U-5"]["date"] == "13.12.2026"  # дата рахунку + 1 день
    assert plan_receipts(j, mapping, {o["key"] for o in out}, units) == []
