"""Prompts for each AI task. These are the first layer only: Python checks every answer."""
import json

from pydantic import BaseModel

RULES = """You are part of SkillBridge Resume, which tailors resumes using verified skills only.
Hard rules:
- Never invent skills, tools, employers, titles, dates, degrees, certifications or numbers.
- Only use facts present in the resume text, the user's proof, or the user's metric answers.
- Personal details appear as placeholders like [NAME] or [EMAIL]. Leave them untouched.
- Reply with a single JSON object that matches the JSON schema given. No prose, no code fences."""

TASKS = {
    "parse_resume": (
        "Split this resume into structured sections. Copy every bullet's text exactly as written, "
        "word for word; do not fix, shorten or merge bullets. Use empty strings for missing dates. "
        "Use any id values; they are replaced by the app."
    ),
    "parse_job": (
        "Extract the job's requirements. must_have = required skills; nice_to_have = preferred skills; "
        "domain_keywords = industry or domain terms. Use short skill names (\"Python\", not "
        "\"Strong Python experience\"). dealbreakers = hard eligibility requirements such as work "
        "authorization, clearance, location, or a required degree. min_years = required years of "
        "experience as an integer, or null."
    ),
    "analyze": (
        "For every skill in must_have, nice_to_have and domain_keywords, decide its status: "
        "matched = clearly demonstrated in an experience or project bullet; weak = only listed in a "
        "skills section or implied; missing = absent. For matched and weak, `evidence` MUST be an "
        "exact quote copied from the resume text (the app rejects quotes it cannot find). Also rate "
        "experience and seniority 0-100 against the job, and judge each dealbreaker as met, unclear "
        "or failed. Use 'unclear' when the resume doesn't say."
    ),
    "impact_questions": (
        "Pick up to 5 bullets that would be stronger with a measurable result and that relate to the "
        "job. For each, ask one short question the candidate can answer with a real number "
        "(time saved, percentage, users, money). Use the bullet ids given."
    ),
    "tailor": (
        "Rewrite bullets to fit the job. Return rewrites ONLY for bullet ids that you improve; "
        "omit the rest. A rewrite may reword, reorder emphasis and use the job's terminology for "
        "skills the candidate verifiably has. It may only add a number if it appears in the original "
        "bullet or the candidate's metric answer for that bullet, and may only mention a skill from "
        "verified_skills if that skill's proof belongs to the same job or project. Also write a 2-3 "
        "sentence summary using only verified facts. Give a one-line reason for each rewrite."
    ),
    "roadmap": (
        "For each skill the candidate chose to learn, give a practical plan: why it matters for this "
        "job, 3-5 concrete topics to learn, one mini-project that would prove it, an estimate in weeks, "
        "and interview_tip: one honest sentence the candidate could say about it while still learning."
    ),
    "kit": (
        "Write an application kit from the final resume: a cover letter under 300 words, a recruiter "
        "message under 80 words, and 4-6 likely interview_questions. Mark each question kind='strength' "
        "if the resume supports it, or kind='gap' if it is about a skill in learn_skills. Use only facts "
        "from the resume. Sign off with [NAME]."
    ),
}


def build(task: str, payload: dict, schema: type[BaseModel]) -> tuple[str, str]:
    if task not in TASKS:
        raise KeyError(f"unknown AI task: {task}")
    system = f"{RULES}\n\nJSON schema for your reply:\n{json.dumps(schema.model_json_schema())}"
    user = f"Task: {TASKS[task]}\n\nInput:\n{json.dumps(payload, ensure_ascii=False, indent=1)}"
    return system, user
