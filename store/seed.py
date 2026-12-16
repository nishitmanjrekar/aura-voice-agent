from datetime import timedelta

PRODUCTS = [  # sku, name, category, return days, warranty months, paise, stock, specs
    ("EAR-01", "Wireless Earbuds", "audio", 7, 12, 2499_00, 40, "Bluetooth 5.3, 30h battery, IPX4"),
    ("HPH-01", "Noise Cancelling Headphones", "audio", 7, 12, 7999_00, 12, "Bluetooth 5.2, ANC, 40h, 3.5mm"),
    ("LAP-01", "14-inch Laptop", "computers", 7, 12, 54990_00, 5, "16GB RAM, 512GB SSD, Wi-Fi 6, USB-C charging"),
    ("CHG-01", "65W USB-C Charger", "accessories", 10, 6, 1899_00, 0, "65W USB-C PD"),
    ("RTR-01", "Wi-Fi Router", "networking", 10, 36, 3199_00, 9, "Wi-Fi 6, 4 gigabit LAN ports"),
]


def seed(db, now):
    """Fake data. Dates are relative to `now`, so the demo never goes stale."""
    db.run("INSERT INTO customers VALUES ('c1','Asha Rao','9000000001')")
    db.run("INSERT INTO customers VALUES ('c2','Ravi Shah','9000000002')")
    for p in PRODUCTS:
        db.run("INSERT INTO products (sku,name,category,return_window_days,warranty_months,price_paise,stock,specs) VALUES (?,?,?,?,?,?,?,?)", *p)
    orders = [  # number, customer, status, days ago delivered, item, sku, paise
        ("ORD-101", "c1", "delivered", 2, "i1", "EAR-01", 2499_00),
        ("ORD-102", "c1", "delivered", 3, "i2", "LAP-01", 54990_00),
        ("ORD-103", "c1", "delivered", 90, "i3", "RTR-01", 3199_00),
        ("ORD-104", "c1", "shipped", None, "i4", "EAR-01", 2499_00),
        ("ORD-105", "c1", "processing", None, "i6", "CHG-01", 1899_00),
        ("ORD-201", "c2", "delivered", 1, "i5", "EAR-01", 2499_00),
    ]
    for number, cust, status, ago, item, sku, paise in orders:
        delivered = None if ago is None else (now - timedelta(days=ago)).isoformat()
        placed = (now - timedelta(days=(ago or 0) + 3)).isoformat()
        db.run("INSERT INTO orders VALUES (?,?,?,?,?,'prepaid',?,?,?)",
               number, cust, status, placed, delivered,
               *(("DemoPost", "DP-104", (now + timedelta(days=2)).date().isoformat())
                 if status == "shipped" else (None, None, None)))
        db.run("INSERT INTO order_items VALUES (?,?,?,?,?)",
               item, number, sku, paise, f"SN-{item}")
    db.commit()
