-- Optional: create sample data tables if they do not exist yet.

create table if not exists public.sales_demo (
  order_date date,
  region text,
  customer_name text,
  amount numeric(12,2)
);

create table if not exists public.logistics_demo (
  shipment_date date,
  destination_region text,
  status text,
  on_time boolean
);

truncate table public.sales_demo;
truncate table public.logistics_demo;

insert into public.sales_demo (order_date, region, customer_name, amount) values
('2026-01-01','North','Acme Corp',1200.00),
('2026-01-03','South','Beta LLC',800.00),
('2026-01-07','West','Gamma Inc',1530.00),
('2026-01-11','North','Delta Co',640.00),
('2026-01-15','East','Acme Corp',990.00);

insert into public.logistics_demo (shipment_date, destination_region, status, on_time) values
('2026-01-01','North','Delivered',true),
('2026-01-02','South','Delivered',false),
('2026-01-04','East','In Transit',false),
('2026-01-09','West','Delivered',true),
('2026-01-12','North','Delivered',true);
