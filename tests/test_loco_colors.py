from src.purchasing.loco_colors import YELLOW, plan

Y, W, RED = [YELLOW] * 4, [None] * 4, [{"red": 1, "green": .2, "blue": .2}] * 4
APPROX = [{"red": 1, "green": 0.89411765, "blue": 0.4}] * 4  # так колір повертає Google


def test_plan():
    rows = [(3, "Код", "Товар", W), (5, "U-5-50", "Крем, 50 мл", W), (6, "U-5", "Крем", APPROX), (7, "U-14", "Тонер", Y),
            (8, "U-14-150", "Тонер", RED), (9, "U-9", "Гель", W), (10, "U-5-100", "Крем", RED), (11, "", "РАЗОМ", Y),
            (12, "S4-27", "НЕВАГОМИЙ КРЕМ-ГЕЛЬ SPF50", [{"red": 1, "green": 1, "blue": 1}] * 4)]
    on, off, manual = plan(rows, {"U-5", "Крем-гель SPF 50 S4D"})
    assert on == [5, 12]       # нові локомотиви без кольору
    assert off == [7]          # вибув зі списку → знімаємо лише свій жовтий
    assert manual == [10]      # ручний колір лишаємо
    assert plan(rows, set())[0] == []
