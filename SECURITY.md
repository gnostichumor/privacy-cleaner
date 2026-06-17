# Security Policy

`privacy-cleaner` (open-delete) is a privacy and security tool: it submits
outbound legal opt-out requests to data brokers on a user's behalf, handles
email credentials and personal information, and drives a headless browser
against third-party sites. Because of this, we take security reports
seriously and ask that they be disclosed responsibly.

## Reporting a Vulnerability

**Please do not file a public GitHub issue for security reports.** Public
issues are visible to everyone and can expose users before a fix is available.

Instead, report vulnerabilities privately via GitHub's private security
advisory workflow:

1. Go to the repository's **Security** tab.
2. Click **Report a vulnerability**.
3. Describe the issue, including steps to reproduce, affected versions, and any
   proof-of-concept you can share.

This opens a private advisory visible only to the maintainers, so the issue can
be triaged and fixed before public disclosure.

## Acknowledgement Timeframe

We aim to acknowledge new reports within a few days (typically 2-3 business
days). After triage we will keep you updated on remediation progress and
coordinate a disclosure timeline with you.

## Supported Versions

Only the latest release and the `main` branch are supported with security
fixes. Please verify that an issue reproduces on the current `main` branch
before reporting.

| Version        | Supported          |
| -------------- | ------------------ |
| `main` / latest | :white_check_mark: |
| older releases  | :x:                |

## Scope

The following areas are explicitly in scope for security reports:

- **Authentication** — the API-key auth protecting `/api/*` routes.
- **Secret handling** — storage and exposure of SMTP/IMAP credentials,
  CapSolver keys, and other secrets (including `SecretStr` handling and
  environment-based config).
- **SSRF protections** — the browser engine's HTTPS-only and private-IP
  blocking safeguards.
- **Broker-automation surface** — the declarative form-action execution,
  template/variable resolution, and confirmation-link handling that drive
  outbound requests.

Reports that fall outside these areas are still welcome, but the items above
are our highest priority.
