"""The claim guard: Python's final say on every AI edit.

An edit is rejected if it adds a number, a known tool, or a job-description
skill that isn't already in its allowed sources: the original bullet, the
user's proof for skills used in that same job or project, and the user's
metric answer for that bullet. Rejected edits leave the original bullet as is.
Manual edits by the user go through the same check but only get warnings.
"""
from dataclasses import dataclass, field

from app.services.text_utils import mentions, numbers_in

# Common tools and technologies. A rewrite may not introduce any of these
# unless a source mentions them, even when the job description doesn't list them.
# Names that are also everyday words (Go, Swift, Express, Excel, Spring, REST)
# are left out: they would flag ordinary phrasing like "go live" or "the rest".
KNOWN_TOOLS = [
    "Python", "Java", "JavaScript", "TypeScript", "Golang", "Rust", "C++", "C#", "Ruby", "PHP", "Kotlin",
    "Scala", "SQL", "NoSQL", "Bash", "PowerShell",
    "React", "Angular", "Vue", "Svelte", "Next.js", "Node.js", "Express.js", "Django", "Flask", "FastAPI",
    "Spring Boot", "Rails", ".NET", "Laravel", "GraphQL", "gRPC", "Tailwind",
    "PostgreSQL", "MySQL", "SQLite", "MongoDB", "Redis", "Elasticsearch", "Cassandra", "DynamoDB",
    "Snowflake", "BigQuery", "Kafka", "RabbitMQ", "Celery", "Airflow", "Spark", "Hadoop", "dbt",
    "AWS", "Azure", "GCP", "Google Cloud", "Docker", "Kubernetes", "Terraform", "Ansible", "Jenkins",
    "GitHub Actions", "GitLab CI", "CircleCI", "Helm", "Prometheus", "Grafana", "Datadog", "Splunk",
    "Linux", "Nginx", "Lambda", "S3", "EC2",
    "TensorFlow", "PyTorch", "scikit-learn", "Pandas", "NumPy", "LLM", "Machine Learning",
    "Tableau", "Power BI", "Looker", "Salesforce", "HubSpot", "Jira", "Figma", "SAP",
    "pytest", "Jest", "Selenium", "Cypress", "Playwright",
]


@dataclass
class GuardResult:
    ok: bool
    problems: list[str] = field(default_factory=list)


def check(
    original: str,
    revised: str,
    sources: list[str],
    job_skills: list[str],
) -> GuardResult:
    """Compare a revised bullet with what it is allowed to draw on."""
    allowed_text = "\n".join([original, *sources])
    problems: list[str] = []

    new_numbers = numbers_in(revised) - numbers_in(allowed_text)
    for n in sorted(new_numbers):
        problems.append(f"adds the number “{n}”, which isn't in your original or your answers")

    seen = set()
    for term in [*job_skills, *KNOWN_TOOLS]:
        key = term.lower()
        if key in seen:
            continue
        seen.add(key)
        if mentions(revised, term) and not mentions(allowed_text, term):
            problems.append(f"adds “{term}”, which you haven't shown for this role")

    return GuardResult(ok=not problems, problems=problems)
