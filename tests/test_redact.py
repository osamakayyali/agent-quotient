import time
import unittest

from aq.redact import PATTERNS, redact


class RedactTests(unittest.TestCase):
    def check(self, text, secret, kind):
        out = redact(text)
        self.assertNotIn(secret, out)
        self.assertIn("[REDACTED:%s]" % kind, out)
        return out

    def test_anthropic_key(self):
        secret = "sk-ant-api03-" + "x" * 40
        out = self.check("key is %s ok" % secret, secret, "anthropic_key")
        self.assertNotIn("openai_key", out)

    def test_openai_key(self):
        for secret in ("sk-" + "a" * 48, "sk-proj-" + "b" * 40):
            self.check("use %s here" % secret, secret, "openai_key")

    def test_stripe_key(self):
        for secret in ("sk_live_" + "x" * 24, "rk_live_" + "y" * 24):
            self.check("stripe %s" % secret, secret, "stripe_key")

    def test_aws_key(self):
        secret = "AKIA" + "X" * 16
        self.check("aws " + secret, secret, "aws_key")

    def test_twilio_sid(self):
        for prefix in ("AC", "SK"):
            secret = prefix + "0" * 32
            self.check("sid " + secret, secret, "twilio_sid")

    def test_github_token(self):
        for secret in ("ghp_" + "x" * 36, "gho_" + "x" * 36, "github_pat_" + "x" * 30):
            self.check("token %s" % secret, secret, "github_token")

    def test_gitlab_token(self):
        for prefix in ("glpat-", "gloas-", "glrt-", "gldt-"):
            secret = prefix + "x" * 20
            self.check("token %s" % secret, secret, "gitlab_token")

    def test_slack_token(self):
        for secret in ("xoxb-" + "1" * 12 + "-" + "x" * 20, "xapp-1-" + "x" * 20):
            self.check("slack %s" % secret, secret, "slack_token")

    def test_huggingface_token(self):
        secret = "hf_" + "x" * 34
        self.check("hf " + secret, secret, "huggingface_token")

    def test_npm_token(self):
        secret = "npm_" + "x" * 36
        self.check("npm " + secret, secret, "npm_token")

    def test_pypi_token(self):
        secret = "pypi-" + "x" * 50
        self.check("pypi " + secret, secret, "pypi_token")

    def test_supabase_key(self):
        for secret in ("sb_secret_" + "x" * 24, "sbp_" + "a" * 40):
            self.check("supabase %s" % secret, secret, "supabase_key")

    def test_yk_key(self):
        secret = "yk_" + "x" * 30
        self.check("key " + secret, secret, "yk_key")

    def test_google_credentials(self):
        for secret in (
            "AIza" + "x" * 35,
            "1//0" + "x" * 40,
            "GOCSPX-" + "x" * 28,
        ):
            self.check("google %s" % secret, secret, "google_key")

    def test_azure_account_key(self):
        secret = "AccountKey=" + "Ab1+/" * 10 + "=="
        self.check("conn;%s;" % secret, "Ab1+/Ab1+/", "azure_key")

    def test_cloudflare_tokens(self):
        for secret in ("v1.0-" + "a" * 24 + "-" + "b" * 40, "cfut_" + "x" * 40, "cfat_" + "x" * 40):
            self.check("cf %s" % secret, secret, "cloudflare_key")

    def test_cloudflare_headers(self):
        out = self.check("curl -H 'X-Auth-Key: abcdef123456' ", "abcdef123456", "cloudflare_header")
        self.check("X-Auth-Email: someone@example.org", "someone@example.org", "cloudflare_header")
        self.assertIn("curl", out)

    def test_oauth_params(self):
        self.check("?oauth_token=abc123def456&x=1", "abc123def456", "oauth_token")
        out = self.check("refresh_token=zzzz9999yyyy", "zzzz9999yyyy", "oauth_token")
        self.assertNotIn("refresh_token=z", out)

    def test_jwt(self):
        secret = "eyJ" + "a" * 20 + ".eyJ" + "b" * 20 + "." + "c" * 20
        self.check("jwt %s end" % secret, secret, "jwt")

    def test_bearer_token(self):
        secret = "abcDEF123456ghiJKL7890"
        self.check("Authorization: Bearer %s" % secret, secret, "bearer_token")

    def test_pem_key(self):
        body = "MIIEvQIBADANBgkqhkiG9w0BAQEFAASC" * 2
        full = "-----BEGIN PRIVATE KEY-----\n%s\n-----END PRIVATE KEY-----" % body
        self.check("before\n%s\nafter" % full, body, "pem_key")

    def test_pem_key_truncated(self):
        body = "MIIEvQIBADANBgkqhkiG9w0BAQEFAASC"
        self.check("-----BEGIN RSA PRIVATE KEY-----\n%s\n" % body, body, "pem_key")
        self.check("%s\n-----END RSA PRIVATE KEY-----" % body, body, "pem_key")

    def test_db_url(self):
        for url in (
            "postgres://admin:hunter2pw@db.example.com:5432/app",
            "postgresql://admin:hunter2pw@db.example.com/app",
            "redis://:hunter2pw@cache.example.com:6379",
            "mysql://root:hunter2pw@localhost/db",
            "mongodb://u:hunter2pw@h1,h2/db",
            "amqp://guest:hunter2pw@mq.example.com",
        ):
            self.check("DB is %s ok" % url, "hunter2pw", "db_url")

    def test_url_credentials(self):
        self.check("clone https://bob:hunter2pw@github.com/x/y.git", "hunter2pw", "url_credentials")
        tok = "A" * 30
        self.check("clone https://%s@github.com/x/y.git" % tok, tok, "url_credentials")

    def test_env_assignment(self):
        cases = [
            ("API_KEY=abcd1234efgh", "abcd1234efgh"),
            ("export STRIPE_SECRET_KEY='abcd1234efgh'", "abcd1234efgh"),
            ("SECRET: abcd1234efgh", "abcd1234efgh"),
            ('{"CLIENT_SECRET": "abcd 1234 efgh"}', "abcd 1234 efgh"),
            ("DATABASE_PASSWORD = abcd1234efgh", "abcd1234efgh"),
        ]
        for text, secret in cases:
            self.check(text, secret, "env_assignment")

    def test_secrets_in_shell_commands(self):
        cases = [
            ("mysql -u root -pS3cretPass db", "S3cretPass", "cli_password", "mysql -u root -p"),
            ("mysql -p'S3 cret' db", "S3 cret", "cli_password", "mysql -p"),
            ("mysqldump --password=S3cretPass db", "S3cretPass", "cli_password", "--password="),
            ("mysql --password S3cretPass db", "S3cretPass", "cli_password", "--password "),
            ("curl -u admin:password123 https://a", "password123", "basic_auth", "curl -u admin:"),
            ("curl -s --user admin:password123 https://a", "password123", "basic_auth", "--user admin:"),
            ("aws configure set aws_secret_access_key wJalrXUtnFEMIK7MDENGbPxRfiCY", "wJalrXUtnFEMIK7MDENGbPxRfiCY",
             "aws_secret", "aws_secret_access_key "),
            ("echo hunter22pw | sudo -S apt install x", "hunter22pw", "cli_password", "| sudo -S apt"),
            ("echo 'hunter22pw' | sudo -kS ls", "hunter22pw", "cli_password", "sudo -kS ls"),
            ("PGPASSWORD=hunter22pw psql", "hunter22pw", "env_assignment", " psql"),
            ("GH_TOKEN=abcd1234 gh pr list", "abcd1234", "env_assignment", " gh pr list"),
            ("APP_SECRET=abcd1234 ./run", "abcd1234", "env_assignment", " ./run"),
            ("DEPLOY_KEY=abcd1234 ./run", "abcd1234", "env_assignment", " ./run"),
        ]
        for text, secret, kind, kept in cases:
            out = self.check(text, secret, kind)
            self.assertIn(kept, out)
            self.assertEqual(redact(out), out)

    def test_ordinary_flags_untouched(self):
        for text in ("mysql -p", "mysql -u root -p mydb", "ls -p", "grep -p foo x", "ssh -p2222 host",
                     "curl -u root https://a", "docker run -u 1000:1000 img", "echo hi | sudo tee x",
                     "docker login --password-stdin", "set aws_secret_access_key later"):
            self.assertEqual(redact(text), text)

    def test_password_phrase(self):
        out = redact("the password is Hunter22* so")
        self.assertNotIn("Hunter22*", out)
        self.assertIn("[REDACTED:password]", out)
        for text in ("Password: Hunter22*", "PASSWORD IS Hunter22*", "password=Hunter22*"):
            self.assertNotIn("Hunter22*", redact(text))

    def test_email(self):
        self.check("mail jane.k+x@example.co.uk please", "jane.k+x@example.co.uk", "email")

    def test_plain_text_untouched(self):
        text = "Let me fix this bug in the parser and then run the tests, thanks."
        self.assertEqual(redact(text), text)

    def test_near_misses_untouched(self):
        text = (
            "The skills task will ask about AC power and the SKU for the github_page. "
            "Using sk alone, risk-management-planning-session, task-based-prioritisation-framework, "
            "glass-transition-temperature-notes, and the Bearer token docs; "
            "see https://github.com/foo/bar and user@ is not an email. "
            "PRIMARY KEY (id), key: value, the token limit is 4096, hf_ prefix, npm_ scripts."
        )
        self.assertEqual(redact(text), text)

    def test_replacement_format_and_patterns(self):
        self.assertEqual(redact("mail a@b.io now"), "mail [REDACTED:email] now")
        self.assertEqual(redact("API_KEY=abcd1234efgh"), "[REDACTED:env_assignment]")
        for kind, pat in PATTERNS:
            self.assertRegex(kind, r"^[a-z_]+$")
            self.assertTrue(hasattr(pat, "pattern"))

    def assertFast(self, text, unchanged=True, limit=1.0):
        start = time.perf_counter()
        out = redact(text)
        elapsed = time.perf_counter() - start
        self.assertLess(elapsed, limit, "redact took %.2fs on %r..." % (elapsed, text[:30]))
        if unchanged:
            self.assertEqual(out, text)

    def test_no_redos_on_long_runs(self):
        n = 50000
        self.assertFast("A" * n + "!")
        self.assertFast("A" * n)
        self.assertFast("A+/=" * (n // 4) + "!")
        self.assertFast(("A" * 20 + "\n") * (n // 21) + "!")
        self.assertFast(" " * n + "x")

    def test_no_redos_on_email_and_url_shapes(self):
        n = 50000
        self.assertFast("a@a." * (n // 4), unchanged=False)
        self.assertFast("a@" + "a." * (n // 2))
        self.assertFast("a" * n + "@")
        self.assertFast("." * n + "@a.b")
        self.assertFast("http://" + "a" * n)
        self.assertFast("http://" + "a:" * (n // 2))
        self.assertFast("http://" + "a" * n + ":")
        self.assertFast("a://" * (n // 4), unchanged=False)
        self.assertFast("postgres://" + "u" * n)
        self.assertFast("x" * n + "://")

    def test_no_redos_on_pem_and_misc_shapes(self):
        n = 50000
        self.assertFast("-----BEGIN PRIVATE KEY-----" * (n // 27), unchanged=False)
        self.assertFast("-----END PRIVATE KEY-----" * (n // 25), unchanged=False)
        self.assertFast("-----BEGIN PRIVATE KEY-----\n" + "A" * n + "!", unchanged=False)
        self.assertFast("API_KEY" * (n // 7))
        self.assertFast("password " * (n // 9))
        self.assertFast("Bearer " * (n // 7))
        self.assertFast("sk-" * (n // 3), unchanged=False)
        self.assertFast("eyJ" + "a" * n + ".")
        self.assertFast("mysql -p " * (n // 9))
        self.assertFast("curl -u a " * (n // 10))
        self.assertFast("echo a | sudo -x " * (n // 17))

    def test_pem_with_trailing_prose_keeps_prose(self):
        body = "MIIEvQIBADANBgkqhkiG9w0BAQEFAASC"
        out = redact("see this\n%s\n-----END PRIVATE KEY----- and more text" % body)
        self.assertEqual(out, "see this\n[REDACTED:pem_key] and more text")

    def test_idempotent(self):
        once = redact("key sk-ant-api03-" + "x" * 40 + " and a@b.com")
        self.assertEqual(redact(once), once)


if __name__ == "__main__":
    unittest.main()
