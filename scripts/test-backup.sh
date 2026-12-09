#!/bin/sh
set -eu
[ "$PGDATABASE" = "arca_dys_test" ] && [ "$PGHOST" = "postgres" ] || exit 2
source_db="backup_source_test_$(date -u +%Y%m%d%H%M%S)_$$"
restore_db="restore_test_$(date -u +%Y%m%d%H%M%S)_$$"
sentinel="SIM-BACKUP-$$"
cleanup() {
  PGDATABASE=postgres dropdb --if-exists "$restore_db"
  PGDATABASE=postgres dropdb --if-exists "$source_db"
}
trap cleanup EXIT
source_revision="$(psql -At -v ON_ERROR_STOP=1 -c 'SELECT version_num FROM alembic_version')"
case "$source_revision" in ''|*[!a-z0-9_]*) exit 2 ;; esac
createdb "$source_db"
pg_dump --schema-only --no-owner --no-acl | psql -d "$source_db" -v ON_ERROR_STOP=1 >/dev/null
export PGDATABASE="$source_db"
psql -v ON_ERROR_STOP=1 <<SQL >/dev/null
INSERT INTO alembic_version(version_num) VALUES ('$source_revision');
INSERT INTO payments(id_payment_mp,status,mont,registered_arca) VALUES ('$sentinel','approved',12345.67,false);
INSERT INTO credit_customers(entry_key,name,search_text,phone,version,last_seq)
  VALUES (md5('$sentinel-person')::uuid::text,'Cliente ficticio de restauración','cliente ficticio de restauracion','1100000000',3,2);
INSERT INTO credit_movements(customer_id,account_seq,entry_key,payload_hash,kind,delta,entry_date,actor)
  SELECT id,1,md5('$sentinel-purchase')::uuid::text,repeat('a',64),'purchase',10000,'2026-11-01','backup-test' FROM credit_customers;
INSERT INTO credit_movements(customer_id,account_seq,entry_key,payload_hash,kind,delta,entry_date,actor)
  SELECT id,2,md5('$sentinel-payment')::uuid::text,repeat('b',64),'payment',-2500,'2026-11-10','backup-test' FROM credit_customers;
INSERT INTO customer_credits(entry_key,customer,amount,observation,entry_date,paid,version)
  VALUES (md5('$sentinel-legacy')::uuid::text,'Nombre anterior ficticio',5000,'Original sin fecha de pago','2020-01-01',true,1);
INSERT INTO credit_legacy_links(legacy_credit_id,entry_key,payload_hash,customer_id,source_hash,actor)
  SELECT old.id,md5('$sentinel-link')::uuid::text,repeat('c',64),person.id,repeat('d',64),'backup-test'
  FROM customer_credits old CROSS JOIN credit_customers person;
UPDATE credit_movements SET observation='Torta ficticia corregida',version=version+1,
  change_key=md5('$sentinel-edit')::uuid::text,change_hash=repeat('e',64),changed_by='backup-test'
  WHERE kind='purchase';
INSERT INTO salary_payments(entry_key,entry_date,employee,amount,medium,version,deleted_at)
  VALUES (md5('$sentinel-salary-deleted')::uuid::text,'2026-11-01','Francisco',1200,'efectivo',2,now()),
         (md5('$sentinel-salary-active')::uuid::text,'2026-11-02','Juan Cruz',500,'mercado pago',1,NULL);
INSERT INTO suppliers(name,name_key,contact,notes,active,version)
  VALUES ('Proveedor ficticio','proveedor ficticio','','',true,1);
INSERT INTO restock_products(name,name_key,search_text,description,presentation,barcode,active,version,created_at,updated_at)
  VALUES ('Envases nuevos','envases nuevos','envases nuevos caja','','Caja','',true,1,now(),now());
INSERT INTO restock_product_suppliers(product_id,supplier_id,preferred,created_at)
  SELECT restock_products.id,suppliers.id,true,now() FROM restock_products CROSS JOIN suppliers;
INSERT INTO restock_needs(request_key,product_id,status,quantity,unit,notes,version,created_at,updated_at)
  SELECT md5('$sentinel-need')::uuid::text,id,'ordered',2.5,'cajas','',4,now(),now() FROM restock_products;
INSERT INTO restock_orders(request_key,request_hash,supplier_id,supplier_name,notes,version,created_at,closed_at)
  SELECT md5('$sentinel-order-' || n)::uuid::text,repeat('f',64),suppliers.id,name,'',1,now(),
    CASE WHEN n = 1 THEN now() END FROM suppliers CROSS JOIN generate_series(1, 2) AS n;
INSERT INTO restock_order_lines(order_id,need_id,product_name,presentation,barcode,search_text,quantity,unit,notes,outcome,receipt_notes,resolved_at)
  SELECT restock_orders.id,restock_needs.id,'Envases anteriores','Caja grande','','envases anteriores caja grande',2.5,'cajas','',
    CASE WHEN closed_at IS NULL THEN 'waiting' ELSE 'undelivered' END,
    CASE WHEN closed_at IS NULL THEN '' ELSE 'Sin entrega' END,closed_at
    FROM restock_orders CROSS JOIN restock_needs;
UPDATE restock_products SET source='dulce-salado', external_id='123', catalog_status='active',
  catalog_product_active=true, catalog_category_id=5, catalog_category_name='Categoría de prueba', catalog_category_active=true;
INSERT INTO restock_catalog_sync(source,last_attempt_at,last_success_at,watermark,last_full_sync_at)
  VALUES ('dulce-salado',now(),now(),now(),now());
INSERT INTO pos_stations(id,name,token_hash,expires_at,login_failures)
  VALUES (md5('$sentinel-station')::uuid,'Puesto ficticio de restauración',repeat('7',64),now() + interval '1 day',0);
INSERT INTO pos_catalog_status(station_id,report_seq,observed_at,catalog_revision,applied_at,pending_sales,pending_labels,received_at)
  SELECT id,7,now(),repeat('b',64),now() - interval '1 minute',2,3,now() FROM pos_stations;
INSERT INTO pos_operators(id,username,password_hash,permissions)
  VALUES (md5('$sentinel-operator')::uuid,'operador-ficticio-backup','sin-acceso-sintetico',ARRAY['open_cash']);
INSERT INTO pos_cash_registers(id,name)
  VALUES (md5('$sentinel-register')::uuid,'Cajon ficticio de restauracion');
INSERT INTO pos_operations(id,station_id,operator_id,occurred_at,command_hash,receipt)
  SELECT md5('$sentinel-shift')::uuid,pos_stations.id,pos_operators.id,'2026-12-08 16:00:00+00',repeat('a',64),
         jsonb_build_object('operation_id',md5('$sentinel-shift')::uuid,'operation_type','open_shift',
                            'resource_id',md5('$sentinel-shift')::uuid,'received_at','2026-12-08T18:00:00Z')
    FROM pos_stations CROSS JOIN pos_operators;
INSERT INTO pos_cash_shifts(id,cash_register_id,opened_at,business_date,opening_cash)
  VALUES (md5('$sentinel-shift')::uuid,md5('$sentinel-register')::uuid,'2026-12-08 16:00:00+00','2026-12-08',500);
INSERT INTO pos_recovery_imports(operation_id,kind,cutoff,imported_by,note,imported_at)
  VALUES (md5('$sentinel-shift')::uuid,'open_shift','2026-12-08 15:00:00+00','Encargada ficticia',
          'Copia de prueba','2026-12-08 18:00:00+00');
INSERT INTO users(username,password_hash,role) VALUES ('backup-csv','sin-acceso-sintetico','admin');
INSERT INTO supplier_price_batches(id,supplier_id,list_date,uploaded_by,uploaded_at,origin,filename,sha256,encoding,state,row_count,candidate_count)
  SELECT md5('$sentinel-csv')::uuid,suppliers.id,'2027-02-01',users.id,now(),'Descarga programada','lista.csv',
    repeat('c',64),'utf-8','validated',1,1 FROM suppliers CROSS JOIN users;
INSERT INTO supplier_price_downloads(supplier_id,batch_id,attempted_at,finished_at,state,message)
  SELECT supplier_id,id,now(),now(),'imported','Lista guardada para revisión.' FROM supplier_price_batches;
INSERT INTO supplier_price_downloads(supplier_id,attempted_at,finished_at,state,message)
  SELECT id,now(),now(),'format_changed','Revisá el formato.' FROM suppliers;
SQL
output="$(sh /scripts/backup-db.sh)"
printf '%s\n' "$output"
dump_file="$(printf '%s\n' "$output" | sed -n 's/^Backup guardado: //p')"
sha256sum -c "$dump_file.sha256"
createdb "$restore_db"
pg_restore --exit-on-error --no-owner --no-acl --dbname="$restore_db" "$dump_file"
restored="$(psql -d "$restore_db" -At -v ON_ERROR_STOP=1 -c "SELECT mont::numeric(12,2) FROM payments WHERE id_payment_mp = '$sentinel'")"
[ "$restored" = "12345.67" ]
revision="$(psql -d "$restore_db" -At -v ON_ERROR_STOP=1 -c 'SELECT version_num FROM alembic_version')"
[ "$revision" = "$source_revision" ]
credit_balance="$(psql -d "$restore_db" -At -v ON_ERROR_STOP=1 -c 'SELECT sum(delta)::numeric(18,0) FROM credit_movements')"
[ "$credit_balance" = "7500" ]
[ "$(psql -d "$restore_db" -At -v ON_ERROR_STOP=1 -c 'SELECT phone FROM credit_customers')" = "1100000000" ]
[ "$(psql -d "$restore_db" -At -v ON_ERROR_STOP=1 -c 'SELECT count(*) FROM credit_movement_changes')" = "1" ]
[ "$(psql -d "$restore_db" -At -v ON_ERROR_STOP=1 -c 'SELECT count(*) FROM credit_movements')" = "2" ]
[ "$(psql -d "$restore_db" -At -v ON_ERROR_STOP=1 -c 'SELECT count(*) FROM credit_legacy_links WHERE opening_movement_id IS NULL')" = "1" ]
[ "$(psql -d "$restore_db" -At -v ON_ERROR_STOP=1 -c 'SELECT count(*) FROM customer_credits WHERE paid AND paid_date IS NULL AND paid_at IS NULL')" = "1" ]
if psql -d "$restore_db" -v ON_ERROR_STOP=1 -c "UPDATE credit_movements SET observation='SIM-CHANGED'" >/dev/null 2>&1; then
  printf 'Error: faltan protecciones del historial restaurado\n' >&2
  exit 1
fi
if psql -d "$restore_db" -v ON_ERROR_STOP=1 -c "UPDATE customer_credits SET observation='SIM-CHANGED'" >/dev/null 2>&1; then
  printf 'Error: el registro anterior vinculado perdió su protección\n' >&2
  exit 1
fi
if psql -d "$restore_db" -v ON_ERROR_STOP=1 -c 'DELETE FROM credit_movement_changes' >/dev/null 2>&1; then
  printf 'Error: el historial de correcciones restaurado perdió su protección\n' >&2
  exit 1
fi
[ "$(psql -d "$restore_db" -At -v ON_ERROR_STOP=1 -c 'SELECT count(*) FROM salary_payments')" = "2" ]
[ "$(psql -d "$restore_db" -At -v ON_ERROR_STOP=1 -c 'SELECT sum(amount)::numeric(18,0) FROM salary_payments WHERE deleted_at IS NULL')" = "500" ]
[ "$(psql -d "$restore_db" -At -v ON_ERROR_STOP=1 -c 'SELECT count(*) FROM salary_payments WHERE deleted_at IS NOT NULL AND amount=1200 AND version=2')" = "1" ]
[ "$(psql -d "$restore_db" -At -v ON_ERROR_STOP=1 -c "SELECT count(*) FROM restock_order_lines WHERE product_name = 'Envases anteriores' AND quantity = 2.5")" = "2" ]
[ "$(psql -d "$restore_db" -At -v ON_ERROR_STOP=1 -c "SELECT outcome FROM restock_order_lines WHERE receipt_notes = 'Sin entrega'")" = "undelivered" ]
[ "$(psql -d "$restore_db" -At -v ON_ERROR_STOP=1 -c 'SELECT status FROM restock_needs')" = "ordered" ]
[ "$(psql -d "$restore_db" -At -v ON_ERROR_STOP=1 -c 'SELECT count(*) FROM restock_product_suppliers WHERE preferred')" = "1" ]
[ "$(psql -d "$restore_db" -At -v ON_ERROR_STOP=1 -c "SELECT count(*) FROM restock_products WHERE external_id = '123' AND catalog_product_active AND catalog_category_id = 5")" = "1" ]
[ "$(psql -d "$restore_db" -At -v ON_ERROR_STOP=1 -c 'SELECT count(*) FROM restock_catalog_sync WHERE watermark IS NOT NULL AND last_full_sync_at IS NOT NULL')" = "1" ]
[ "$(psql -d "$restore_db" -At -v ON_ERROR_STOP=1 -c "SELECT count(*) FROM pos_catalog_status JOIN pos_stations ON pos_stations.id = station_id WHERE report_seq = 7 AND catalog_revision = repeat('b',64) AND pending_sales = 2 AND pending_labels = 3 AND applied_at < observed_at AND observed_at = received_at")" = "1" ]
[ "$(psql -d "$restore_db" -At -v ON_ERROR_STOP=1 -c "SELECT count(*)
  FROM pos_recovery_imports JOIN pos_operations ON operation_id = pos_operations.id
  JOIN pos_cash_shifts ON pos_cash_shifts.id = operation_id
  WHERE operation_id = md5('$sentinel-shift')::uuid AND kind = 'open_shift'
    AND cutoff = '2026-12-08 15:00:00+00' AND imported_at = '2026-12-08 18:00:00+00'
    AND imported_by = 'Encargada ficticia' AND note = 'Copia de prueba'
    AND opening_cash = 500 AND receipt->>'operation_type' = 'open_shift'")" = "1" ]
[ "$(psql -d "$restore_db" -At -v ON_ERROR_STOP=1 -c "SELECT count(*) FROM supplier_price_downloads JOIN supplier_price_batches ON batch_id = supplier_price_batches.id WHERE supplier_price_downloads.state = 'imported' AND filename = 'lista.csv'")" = "1" ]
[ "$(psql -d "$restore_db" -At -v ON_ERROR_STOP=1 -c "SELECT count(*) FROM supplier_price_downloads WHERE state = 'format_changed' AND batch_id IS NULL")" = "1" ]
if psql -d "$restore_db" -v ON_ERROR_STOP=1 -c "INSERT INTO restock_needs
 (request_key,product_id,status,unit,notes,version,created_at,updated_at)
 SELECT md5('$sentinel-duplicate-need')::uuid::text,product_id,'pending','','',1,now(),now() FROM restock_needs" >/dev/null 2>&1; then
  printf 'Error: falta la restricción de faltantes activos en la restauración\n' >&2
  exit 1
fi
printf 'Faltantes restaurados: vínculo preferido, solicitud activa única y dos intentos históricos conservados\n'
printf 'Mostral restaurado: revisión aplicada, hora, secuencia y pendientes por puesto\n'
printf 'Descargas de listas restauradas: intento con lote y aviso de cambio de formato\n'
printf 'Sueldos restaurados: pago eliminado conservado, saldo vigente 500\n'
printf 'Restauración comprobada: importe 12345.67 y revisión %s\n' "$revision"
printf 'Fiados restaurados: saldo 7500, 2 movimientos, archivo anterior sin fecha inventada e inmutabilidad activa\n'
