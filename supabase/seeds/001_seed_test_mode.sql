-- Demo dataset registry rows (assumes data tables already exist).
insert into public.datasets (id, display_name, table_name, description)
values
  ('sales_demo', 'Sales Demo', 'sales_demo', 'Sample sales transactions for demo analytics.'),
  ('logistics_demo', 'Logistics Demo', 'logistics_demo', 'Sample shipment and delivery events for demo analytics.')
on conflict (id) do update
set
  display_name = excluded.display_name,
  table_name = excluded.table_name,
  description = excluded.description;

insert into public.dataset_metadata (dataset_id, columns)
values
  (
    'sales_demo',
    '[
      {"column_name":"order_date","description":"Order date","data_type":"date","example_value":"2026-01-15"},
      {"column_name":"region","description":"Sales region","data_type":"text","example_value":"North"},
      {"column_name":"customer_name","description":"Customer","data_type":"text","example_value":"Acme Corp"},
      {"column_name":"amount","description":"Order amount","data_type":"numeric","example_value":"1250.50"}
    ]'::jsonb
  ),
  (
    'logistics_demo',
    '[
      {"column_name":"shipment_date","description":"Shipment creation date","data_type":"date","example_value":"2026-01-15"},
      {"column_name":"destination_region","description":"Destination region","data_type":"text","example_value":"West"},
      {"column_name":"status","description":"Shipment status","data_type":"text","example_value":"Delivered"},
      {"column_name":"on_time","description":"On-time delivery flag","data_type":"boolean","example_value":"true"}
    ]'::jsonb
  )
on conflict (dataset_id) do update
set
  columns = excluded.columns,
  updated_at = now();
