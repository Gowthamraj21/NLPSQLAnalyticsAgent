"""
One-time setup: create the read-only ClickHouse user the chatbot connects as.
Run it with admin rights:   python create_readonly_user.py
The user can only SELECT from the six furniture tables, cannot write, and has hard limits on query time/rows/memory.
"""

import clickhouse_connect

from config import ALLOWED_TABLES, CH_ADMIN_PASSWORD, CH_ADMIN_USER, CH_DATABASE, CH_HOST, CH_PASSWORD, CH_PORT, CH_USER

ch = clickhouse_connect.get_client(host=CH_HOST, port=CH_PORT, username=CH_ADMIN_USER, password=CH_ADMIN_PASSWORD)
pw = CH_PASSWORD.replace("'", "\\'")
ch.command(f"CREATE USER IF NOT EXISTS {CH_USER} IDENTIFIED BY '{pw}'")
ch.command(
    f"ALTER USER {CH_USER} IDENTIFIED BY '{pw}' "
    f"SETTINGS readonly = 2, max_execution_time = 10 MAX 30, max_result_rows MAX 10000, "
    f"max_memory_usage = 2000000000 MAX 4000000000"
)
# note: max_result_rows has no default here on purpose. The app sets 1000 per query (with overflow 'break');
# a default of 1000 would also break the Python driver's own start-up query (about 1,100 rows).
try:  # remove any broad grant made earlier by the loader
    ch.command(f"REVOKE SELECT ON {CH_DATABASE}.* FROM {CH_USER}")
except Exception:
    pass
for t in sorted(ALLOWED_TABLES):
    ch.command(f"GRANT SELECT ON {CH_DATABASE}.{t} TO {CH_USER}")
print(f"User '{CH_USER}' is ready: SELECT-only on {len(ALLOWED_TABLES)} tables of '{CH_DATABASE}'.")
