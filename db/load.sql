-- Run from the aegispay folder:  psql -d aegispay -f db/load.sql
\set ON_ERROR_STOP on
\copy vendors FROM 'data/generated/vendors.csv' CSV HEADER
\copy vendor_bank_accounts FROM 'data/generated/vendor_bank_accounts.csv' CSV HEADER
\copy vendor_contacts FROM 'data/generated/vendor_contacts.csv' CSV HEADER
\copy purchase_orders FROM 'data/generated/purchase_orders.csv' CSV HEADER
\copy invoices FROM 'data/generated/invoices.csv' CSV HEADER
\copy payments (payment_id,invoice_id,amount,destination_account,destination_ifsc,requested_at) FROM 'data/generated/payments.csv' CSV HEADER
