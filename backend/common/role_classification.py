"""Keyword-based technical role classification (fallback when LLM fails).

`is_technical` means: coding/programming interview questions are appropriate.
Mechanical / civil / CAD-heavy engineering without software duties must be False.
"""

# Software / coding signals — avoid bare "engineer" and bare "automation"
# (those match mechanical/industrial roles that do not interview with coding).
_CODING_SIGNALS = [
    "python",
    "java",
    "javascript",
    "typescript",
    "c++",
    "c#",
    "golang",
    "rust",
    "sql",
    "backend",
    "frontend",
    "full stack",
    "fullstack",
    "software engineer",
    "software developer",
    "software development",
    "developer",
    "devops",
    "sre",
    "selenium",
    "kubernetes",
    "docker",
    "microservices",
    "react",
    "node.js",
    "nodejs",
    "coding",
    "programming",
    # Do NOT use bare "software" — matches "SolidWorks software", "CAD software", etc.
    "data engineer",
    "machine learning",
    "ml engineer",
    "qa automation",
    "test automation",
    "ci/cd",
    "api development",
    "rest api",
    "graphql",
    "aws",
    "azure",
    "gcp",
]

_NON_CODING_ROLES = [
    "sales",
    "marketing",
    "human resources",
    "recruiter",
    "customer support",
    "business development",
    "operations manager",
    "office assistant",
]

# Hardware / classical engineering without software duties.
_NON_CODING_ENGINEERING = [
    "mechanical engineer",
    "mechanical engineering",
    "civil engineer",
    "civil engineering",
    "structural engineer",
    "chemical engineer",
    "aerospace engineer",
    "industrial engineer",
    "manufacturing engineer",
    "process engineer",
    "hvac",
    "solidworks",
    "gd&t",
    "gdt",
    "autocad",
    "catia",
    "creo",
    "finite element",
    "pneumatic",
    "hydraulics",
    "bill of material",
    "bills of material",
]


def _haystack(job_title, job_description) -> str:
    return f"{job_title or ''} {job_description or ''}".lower()


def has_coding_signals(job_title, job_description) -> bool:
    haystack = _haystack(job_title, job_description)
    return any(keyword in haystack for keyword in _CODING_SIGNALS)


def is_clear_non_coding_engineering(job_title, job_description) -> bool:
    """True when the role looks like classical/CAD engineering and has no coding signals."""
    if has_coding_signals(job_title, job_description):
        return False
    haystack = _haystack(job_title, job_description)
    return any(keyword in haystack for keyword in _NON_CODING_ENGINEERING)


def classify_job_description_is_technical(job_title, job_description):
    haystack = _haystack(job_title, job_description)

    if has_coding_signals(job_title, job_description):
        return True

    if any(keyword in haystack for keyword in _NON_CODING_ROLES):
        return False

    if is_clear_non_coding_engineering(job_title, job_description):
        return False

    # Bare "engineer" / industrial "automation" alone are not enough.
    return False
