"""Jinja2 email templates for data broker opt-out requests.

All templates are plain text (no HTML). Template variables:
    {{first_name}}, {{last_name}}, {{email}}, {{broker_name}}
"""

from __future__ import annotations

from jinja2 import Template

TEMPLATE_GENERIC = Template(
    """\
Subject: Data Deletion Request — {{broker_name}}

To {{broker_name}},

I am writing to request that you delete all personal information you have \
collected about me, as well as remove me from any and all of your marketing \
databases, people-search databases, and any other data products you maintain \
or sell to third parties.

My information:
- Full name: {{first_name}} {{last_name}}
- Email address: {{email}}

Please confirm in writing once this deletion has been completed. If you \
require any additional information to process this request, please let me \
know what specific information you need and I will provide it promptly.

If I do not receive confirmation of deletion within 30 days, I will follow \
up to ensure compliance.

Thank you for your assistance.

Sincerely,
{{first_name}} {{last_name}}
{{email}}
""",
)

TEMPLATE_CCPA = Template(
    """\
Subject: CCPA Data Deletion and Do Not Sell Request — {{broker_name}}

To {{broker_name}},

Pursuant to the California Consumer Privacy Act (CCPA), I am exercising my \
right to:

1. Request deletion of all personal information you have collected about me.
2. Demand that you do not sell my personal information to any third party.

I reside in California.

My identifying information:
- Full name: {{first_name}} {{last_name}}
- Email address: {{email}}

Under the CCPA, you are required to comply with this verified consumer \
request within 45 days. Please confirm receipt of this request and notify \
me once the deletion has been completed.

If you require additional verification of my identity, please inform me \
of what specific information you need. Note that you may not require me to \
create an account solely for the purpose of submitting this request.

Sincerely,
{{first_name}} {{last_name}}
{{email}}
""",
)

TEMPLATE_CONFIRMATION_REQUIRED = Template(
    """\
Subject: Opt-Out Completion — {{broker_name}}

To {{broker_name}},

I recently initiated an opt-out / data deletion request through your online \
system. I have received a confirmation email from your service indicating \
that I must take additional action to complete the process.

Please process my opt-out request and confirm that my personal information \
has been removed from your databases.

My information:
- Full name: {{first_name}} {{last_name}}
- Email address: {{email}}

If this email has reached the wrong department, please forward it to the \
appropriate team handling data privacy requests.

Thank you.

Sincerely,
{{first_name}} {{last_name}}
{{email}}
""",
)

TEMPLATES: dict[str, Template] = {
    "TEMPLATE_GENERIC": TEMPLATE_GENERIC,
    "TEMPLATE_CCPA": TEMPLATE_CCPA,
    "TEMPLATE_CONFIRMATION_REQUIRED": TEMPLATE_CONFIRMATION_REQUIRED,
}
