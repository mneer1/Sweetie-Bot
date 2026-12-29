import os
import unittest

import _setup  # noqa: F401
from helpers import make_cfg
from sweetie import bootstrap
from sweetie.config import Config
from sweetie.settings import parse_value


class Quiet:
    def __init__(self):
        self.lines = []

    def ok(self, m=""):
        self.lines.append(("ok", m))

    def info(self, m):
        self.lines.append(("info", m))

    def warn(self, m):
        self.lines.append(("warn", m))

    def fail(self, m):
        self.lines.append(("fail", m))


class MiscTests(unittest.TestCase):
    def test_config_defaults_and_problems(self):
        cfg = make_cfg()
        self.assertEqual(cfg.db_backend, "sqlite")
        self.assertEqual(cfg.admin_channel_id, 1516219570694652006)
        self.assertTrue(any("BOT_CONTACT" in m for _, m in cfg.problems()))
        os.environ["DISCORD_BOT_TOKEN"] = ""
        os.environ.pop("TOKEN", None)
        self.assertEqual(Config.load().problems()[0][0], "fatal")
        os.environ["DISCORD_BOT_TOKEN"] = "x"

    def test_mysql_detected_from_railway_vars_and_url(self):
        for k in ("MYSQLHOST", "MYSQLUSER", "MYSQLDATABASE"):
            os.environ[k] = "v"
        self.assertEqual(Config.load().db_backend, "mysql")
        for k in ("MYSQLHOST", "MYSQLUSER", "MYSQLDATABASE"):
            del os.environ[k]
        os.environ["MYSQL_URL"] = "mysql://u:p%40ss@db.host:3307/railway"
        c = Config.load()
        self.assertEqual((c.mysql_host, c.mysql_port, c.mysql_user, c.mysql_password, c.mysql_db),
                         ("db.host", 3307, "u", "p@ss", "railway"))
        del os.environ["MYSQL_URL"]

    def test_settings_validation(self):
        self.assertEqual(parse_value("min_tags", "12"), 12)
        self.assertEqual(parse_value("language", "AR"), "ar")
        self.assertIs(parse_value("nb_auto_reject", "off"), False)
        for key, bad in (("min_tags", "-1"), ("include_mode", "x"), ("nb_threshold", "2"), ("zzz", "1"),
                         ("language", "fr"), ("min_tags", "abc")):
            with self.assertRaises(ValueError):
                parse_value(key, bad)

    def test_bootstrap_nothing_missing_and_optional_missing(self):
        con = Quiet()
        orig = bootstrap._missing
        try:
            bootstrap._missing = lambda needs_mysql: []
            bootstrap.ensure_dependencies(con, False)
            self.assertEqual(con.lines[-1][0], "ok")
            os.environ["SWEETIE_NO_AUTOINSTALL"] = "1"
            bootstrap._missing = lambda needs_mysql: [("PIL", "Pillow", False)]
            con2 = Quiet()
            bootstrap.ensure_dependencies(con2, False)  # optional only -> warns, never exits
            self.assertTrue(any(k == "warn" for k, _ in con2.lines))
            bootstrap._missing = lambda needs_mysql: [("discord", "discord.py", True)]
            with self.assertRaises(SystemExit):
                bootstrap.ensure_dependencies(Quiet(), False)
        finally:
            bootstrap._missing = orig
            os.environ.pop("SWEETIE_NO_AUTOINSTALL", None)


if __name__ == "__main__":
    unittest.main()
