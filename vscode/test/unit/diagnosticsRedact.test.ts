import { expect, it } from "vitest";
import { redact, redactSecrets, redactSecretText } from "../../src/diagnostics/redact";

it("redacts names as whole words only", () => {
  const counts: Record<string, number> = {};
  const out = redact("C:\\Users\\test\\x wintestkit test Massimo me@x.com HOST1 host1x", { user: "test", computer: ["HOST1"], domain: "", home: "C:\\Users\\test" }, counts);
  expect(out).toBe("<home>\\x wintestkit <user> Massimo <email> <computer> host1x");
});

it.each([
  ["password=Hunter2 user=ann", "password=<redacted> user=ann"],
  ["Password: Hunter2", "Password: <redacted>"],
  ["Starting orders.exe --password Hunter2 --mode test", "Starting orders.exe --password <redacted> --mode test"],
  ["orders.exe --db-password=Hunter2", "orders.exe --db-password=<redacted>"],
  ["orders.exe /token:abc /quiet", "orders.exe /token:<redacted> /quiet"],
  ["orders.exe --password \"two words\" next", "orders.exe --password \"<redacted>\" next"],
  ["Server=db;User Id=sa;Password=Hunter2;Encrypt=true", "Server=db;User Id=sa;Password=<redacted>;Encrypt=true"],
  ["DB_PWD=Hunter2", "DB_PWD=<redacted>"],
  ["https://bob:Hunter2@host.example.com/x", "https://<redacted>@host.example.com/x"],
  ["Authorization: Basic dXNlcjpwYXNz", "Authorization: Basic <redacted>"],
  ["Bearer eyJhbGciOiJIUzI1NiJ9.e30", "Bearer <redacted>"],
  ['{"args": ["--password", "Hunter2"], "api_key": "zz"}', '{"args": ["--password", "<redacted>"], "api_key": "<redacted>"}'],
  ["{'password': 'Hunter2'}", "{'password': '<redacted>'}"],
  [String.raw`{"line": "{\"password\": \"Hunter2\", \"n\": 1}"}`, String.raw`{"line": "{\"password\": \"<redacted>\", \"n\": 1}"}`],
])("hides the secret in %s", (text, expected) => {
  expect(redactSecretText(text)).toBe(expected);
  // The settings are redacted before they are written, and then once more as text.
  const counts: Record<string, number> = {};
  expect(redactSecretText(expected, counts)).toBe(expected);
  expect(counts).toEqual({});
});
it.each([
  "Snoop, Version=1.0.0.0, Culture=neutral, PublicKeyToken=31bf3856ad364e35",
  "orders.exe --password --verbose",
  "C:\\apps\\token\\orders.exe",
  '["password", "username"]',
  '{"isPassword": false, "tokens": 5}',
  "Basic properties of the window were read",
  "Pressed the key Enter",
])("keeps %s", (text) => {
  expect(redactSecretText(text)).toBe(text);
});
it("hides arguments and every environment value in settings, and keeps the names", () => {
  const counts: Record<string, number> = {};
  expect(redactSecrets({
    app: {
      path: "C:/orders.exe",
      args: ["--mode", "test", "--password", "Hunter2", "--conn=Server=db;Password=Hunter2", "/token", "abc", "--secret", "--quiet"],
      env: { DB_PWD: "Hunter2", LANG: "en" },
    },
    "run.extraArgs": ["--db-password=Hunter2"],
  }, counts)).toEqual({
    app: {
      path: "C:/orders.exe",
      args: ["--mode", "test", "--password", "<redacted>", "--conn=Server=db;Password=<redacted>", "/token", "<redacted>", "--secret", "--quiet"],
      env: { DB_PWD: "<redacted>", LANG: "<redacted>" },
    },
    "run.extraArgs": ["--db-password=<redacted>"],
  });
  expect(counts).toEqual({ secretValues: 4, environmentValues: 2 });
  expect(redactSecrets({ "app.env": { A: "1" } })).toEqual({ "app.env": { A: "<redacted>" } });
});
it("reads long lines in one go", () => {
  const text = "a".repeat(400_000) + " " + "-".repeat(200_000) + "'\"".repeat(100_000) + " password=x " + "token".repeat(80_000);
  const start = performance.now();
  expect(redactSecretText(text)).toContain(" password=<redacted> ");
  expect(performance.now() - start).toBeLessThan(3000);
});
