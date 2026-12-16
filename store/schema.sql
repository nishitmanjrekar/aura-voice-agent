-- Money is in paise (integers). Written to run on both SQLite and PostgreSQL.
CREATE TABLE customers (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, phone TEXT NOT NULL UNIQUE
);
CREATE TABLE products (
  sku TEXT PRIMARY KEY, name TEXT NOT NULL, category TEXT NOT NULL,
  return_window_days INTEGER NOT NULL CHECK (return_window_days >= 0),
  warranty_months INTEGER NOT NULL CHECK (warranty_months >= 0),
  price_paise INTEGER NOT NULL CHECK (price_paise > 0),
  stock INTEGER NOT NULL CHECK (stock >= 0),
  specs TEXT NOT NULL
);
CREATE TABLE orders (
  order_number TEXT PRIMARY KEY,
  customer_id TEXT NOT NULL REFERENCES customers(id),
  status TEXT NOT NULL CHECK (status IN ('processing','shipped','delivered','cancelled')),
  placed_at TIMESTAMPTZ NOT NULL,
  delivered_at TIMESTAMPTZ,
  payment_method TEXT NOT NULL CHECK (payment_method IN ('prepaid','cod')),
  carrier TEXT, tracking_no TEXT, eta TEXT
);
CREATE TABLE order_items (        -- one row per physical unit
  id TEXT PRIMARY KEY,
  order_number TEXT NOT NULL REFERENCES orders(order_number),
  sku TEXT NOT NULL REFERENCES products(sku),
  price_paise INTEGER NOT NULL,   -- price paid, not today's price
  serial_number TEXT UNIQUE
);
CREATE TABLE sessions (
  id TEXT PRIMARY KEY,
  customer_id TEXT REFERENCES customers(id),  -- NULL until OTP passes
  pending_customer_id TEXT REFERENCES customers(id),
  otp_hash TEXT, otp_expires_at TIMESTAMPTZ,
  otp_attempts INTEGER NOT NULL DEFAULT 0,
  history TEXT NOT NULL DEFAULT '[]',
  created_at TIMESTAMPTZ NOT NULL
);
CREATE TABLE service_requests (
  id TEXT PRIMARY KEY,
  item_id TEXT NOT NULL REFERENCES order_items(id),
  session_id TEXT NOT NULL REFERENCES sessions(id),
  kind TEXT NOT NULL CHECK (kind IN ('return','replacement','warranty','cancel')),
  reason TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('proposed','approved','needs_human','cancelled')),
  created_at TIMESTAMPTZ NOT NULL, confirmed_at TIMESTAMPTZ
);
-- At most one live request per unit, even if two calls race.
CREATE UNIQUE INDEX one_live_request ON service_requests(item_id)
  WHERE status IN ('approved','needs_human');
CREATE TABLE escalations (
  id TEXT PRIMARY KEY,
  session_id TEXT NOT NULL REFERENCES sessions(id),
  request_id TEXT REFERENCES service_requests(id),
  summary TEXT NOT NULL, created_at TIMESTAMPTZ NOT NULL
);
CREATE TABLE audit_log (
  id TEXT PRIMARY KEY, session_id TEXT NOT NULL, action TEXT NOT NULL,
  detail TEXT NOT NULL, created_at TIMESTAMPTZ NOT NULL
);
CREATE TABLE refunds (
  id TEXT PRIMARY KEY, request_id TEXT NOT NULL UNIQUE REFERENCES service_requests(id),
  amount_paise INTEGER NOT NULL CHECK (amount_paise > 0),
  status TEXT NOT NULL CHECK (status IN ('pending','processed')));
