import unittest
from unittest.mock import patch

from sync_engine import (
    get_district_connection,
    get_district_sync_hostatom_connection,
    get_hostatom_connection,
    get_jhcis_connection,
)


class DatabaseCharsetTests(unittest.TestCase):
    @patch("sync_engine.mysql.connector.connect")
    def test_all_mysql_connections_request_utf8mb4(self, connect):
        get_jhcis_connection(
            {"ip": "127.0.0.1", "port": 3333},
            {"database": "jhcisdb", "user": "test", "password": ""},
        )
        get_hostatom_connection({
            "host": "localhost",
            "port": 3306,
            "database": "host_db",
            "user": "test",
            "password": "",
        })
        get_district_connection({
            "host": "localhost",
            "port": 3306,
            "database": "district_db",
            "user": "test",
            "password": "",
        })
        get_district_sync_hostatom_connection({
            "host": "localhost",
            "port": 3306,
            "database": "host_db",
            "user": "test",
            "password": "",
        })

        self.assertEqual(connect.call_count, 4)
        self.assertTrue(all(
            call.kwargs["charset"] == "utf8mb4"
            for call in connect.call_args_list
        ))


if __name__ == "__main__":
    unittest.main()
