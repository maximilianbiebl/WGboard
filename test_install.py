import secrets
import unittest

import install


class InstallerValidationTests(unittest.TestCase):
    def test_domain_rejects_shell_metacharacters(self):
        with self.assertRaises(install.InstallError):
            install.validate_domain("wg.example.com;touch /tmp/nope")

    def test_ssh_context_target_rejects_option_injection_and_embedded_password(self):
        with self.assertRaises(install.InstallError):
            install.ssh_target("ssh://-oProxyCommand=touch")
        with self.assertRaises(install.InstallError):
            install.ssh_target("ssh://user:dummy@server.example.com")
        self.assertEqual(install.ssh_target("ssh://deploy@server.example.com"), "deploy@server.example.com")

    def test_listening_port_parser_uses_local_socket_address(self):
        output = (
            "LISTEN 0 4096 127.0.0.1:443 0.0.0.0:*\n"
            "LISTEN 0 128 [::]:8080 [::]:*\n"
        )

        self.assertEqual(install.parse_listening_ports(output), {443, 8080})

    def test_generated_secrets_are_suitable_for_env_file(self):
        values, initial_password = install.make_env(None, "wg.example.com", 8080, "admin@example.com")

        self.assertRegex(values["DJANGO_SECRET_KEY"], install.SAFE_SECRET_RE)
        self.assertRegex(values["POSTGRES_PASSWORD"], install.SAFE_SECRET_RE)
        self.assertRegex(initial_password, install.SAFE_SECRET_RE)
        self.assertEqual(values["APP_BIND_ADDRESS"], "127.0.0.1")

    def test_compose_version_must_be_at_least_233(self):
        self.assertEqual(install.validate_compose_version("2.40.3"), (2, 40, 3))
        self.assertEqual(install.validate_compose_version("Docker Compose version v2.33.0"), (2, 33, 0))
        with self.assertRaises(install.InstallError):
            install.validate_compose_version("2.32.9")
        with self.assertRaises(install.InstallError):
            install.validate_compose_version("unknown")

    def test_existing_secrets_are_preserved_for_upgrades(self):
        secret_key = secrets.token_urlsafe(32)
        db_password = secrets.token_urlsafe(24)
        admin_password = secrets.token_urlsafe(24)
        old = {
            "DJANGO_SECRET_KEY": secret_key,
            "POSTGRES_DB": "wgboard",
            "POSTGRES_USER": "wgboard",
            "POSTGRES_PASSWORD": db_password,
            "BOOTSTRAP_ADMIN_EMAIL": "admin@example.com",
            "BOOTSTRAP_ADMIN_PASSWORD": admin_password,
        }

        values, initial_password = install.make_env(old, "new.example.com", 8081, "")

        self.assertEqual(initial_password, admin_password)
        self.assertEqual(values["POSTGRES_PASSWORD"], db_password)
        self.assertEqual(values["DJANGO_SECRET_KEY"], secret_key)
        self.assertEqual(values["DOMAIN"], "new.example.com")

    def test_invalid_existing_database_identifier_is_rejected(self):
        old = {
            "DJANGO_SECRET_KEY": secrets.token_urlsafe(32),
            "POSTGRES_DB": "wgboard;drop",
            "POSTGRES_USER": "wgboard",
            "POSTGRES_PASSWORD": secrets.token_urlsafe(24),
            "BOOTSTRAP_ADMIN_EMAIL": "admin@example.com",
            "BOOTSTRAP_ADMIN_PASSWORD": secrets.token_urlsafe(24),
        }

        with self.assertRaises(install.InstallError):
            install.make_env(old, "wg.example.com", 8080, "")


if __name__ == "__main__":
    unittest.main()
