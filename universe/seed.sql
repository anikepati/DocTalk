-- Subset DB baseline (stand-in for the Jailer extract, already masked).
CREATE TABLE customers (cust_id INTEGER PRIMARY KEY, cust_name TEXT NOT NULL);
CREATE TABLE alerts (
  alert_id  INTEGER PRIMARY KEY,
  cust_id   INTEGER NOT NULL REFERENCES customers(cust_id),
  status    TEXT NOT NULL,
  score     INTEGER,
  closed_by TEXT,
  closed_dt TEXT
);
CREATE TABLE alert_audit (
  audit_id  INTEGER PRIMARY KEY AUTOINCREMENT,
  alert_id  INTEGER NOT NULL REFERENCES alerts(alert_id),
  action    TEXT, actor TEXT, comment TEXT,
  created_dt TEXT DEFAULT CURRENT_TIMESTAMP
);
INSERT INTO customers VALUES (1, 'M_8f3a2c'), (2, 'M_1d77e0');
INSERT INTO alerts (alert_id, cust_id, status, score) VALUES
  (101, 1, 'OPEN', 87), (102, 2, 'OPEN', 42), (103, 1, 'OPEN', 65);
