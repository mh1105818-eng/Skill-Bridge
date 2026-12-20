"""The whole user journey through the HTTP routes, using the mock AI."""
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import jobs
from app.services.parsers import extract_text
from tests.conftest import SAMPLE_JOB, make_blank_pdf


@pytest.fixture
def client():
    jobs.run_inline = True
    with TestClient(app) as c:
        yield c
    jobs.run_inline = False


def start_analysis(client, resume_bytes, filename="resume.docx") -> int:
    r = client.post("/analyze", data={"job_text": SAMPLE_JOB},
                    files={"resume": (filename, resume_bytes)}, follow_redirects=False)
    assert r.status_code == 303, r.text
    app_id = int(r.headers["location"].split("/")[2])
    review = client.get(f"/analyze/{app_id}/review")
    assert "Jordan Rivera" in review.text and "[NAME]" in review.text
    r = client.post(f"/analyze/{app_id}/start", data={
        "name": "Jordan Rivera", "email": "jordan.rivera@example.com", "phone": "(555) 123-4567",
        "address": "42 Elm Street, Springfield, IL 62704", "links": "linkedin.com/in/jordanrivera"})
    assert r.status_code == 200
    return app_id


def test_input_errors_are_shown(client):
    r = client.post("/analyze", data={"job_text": "too short"})
    assert r.status_code == 422 and "full job description" in r.text
    r = client.post("/analyze", data={"job_text": SAMPLE_JOB}, files={"resume": ("scan.pdf", make_blank_pdf())})
    assert r.status_code == 422 and "scanned" in r.text
    r = client.post("/analyze", data={"job_text": SAMPLE_JOB})
    assert r.status_code == 422 and "upload a resume" in r.text


def test_full_journey(client, resume_docx):
    app_id = start_analysis(client, resume_docx)

    status = client.get(f"/analyze/{app_id}/status").json()
    assert status["step"] == "ready" and status["finished"]

    dash = client.get(f"/analyze/{app_id}")
    for text in ("Overall fit score", "Dealbreaker check", "Requirements", "Claim or learn", "I have this",
                 "Not yet — learn it", "Impact coach", "Where did you use this?", "Build tailored resume",
                 "Must be authorized to work in the US"):
        assert text in dash.text, text

    # Claim needs real proof and a place
    bad = client.post(f"/analyze/{app_id}/decision", json={"skill": "Docker", "choice": "claim", "proof": "yes"})
    assert bad.status_code == 400
    bad = client.post(f"/analyze/{app_id}/decision", json={
        "skill": "Docker", "choice": "claim", "proof": "Containerised the billing portal with Docker"})
    assert bad.status_code == 400 and "where" in bad.json()["error"].lower()

    r = client.post(f"/analyze/{app_id}/decision", json={
        "skill": "Docker", "choice": "claim", "proof": "Containerised the billing portal with Docker", "used_at": "j2"})
    assert r.status_code == 200
    score_after_claim = r.json()["score"]
    r = client.post(f"/analyze/{app_id}/decision", json={"skill": "Kubernetes", "choice": "learn"})
    assert r.json()["score"] == score_after_claim  # learning doesn't raise the score
    r = client.post(f"/analyze/{app_id}/decision", json={"skill": "Docker", "choice": "clear"})
    assert r.json()["score"] < score_after_claim  # decisions save and update the score
    client.post(f"/analyze/{app_id}/decision", json={
        "skill": "Docker", "choice": "claim", "proof": "Containerised the billing portal with Docker", "used_at": "j2"})
    assert client.post(f"/analyze/{app_id}/metric", json={"bullet_id": "j1b2", "answer": "Cut nightly run time by 50%"}).json()["ok"]

    r = client.post(f"/analyze/{app_id}/generate")
    assert r.url.path == f"/results/{app_id}"
    assert "Suggested changes" in r.text and "50%" in r.text
    assert "Checked against the exported PDF · every employer" in r.text  # locked facts survive export
    assert "+ Docker" in r.text  # keyword chip for the claimed skill

    page = client.get(f"/results/{app_id}")
    import re
    edit_ids = [int(x) for x in re.findall(r'class="edit [^"]*" data-id="(\d+)"', page.text)]
    assert len(edit_ids) >= 2

    # Kit is built from accepted edits only, and goes stale when they change
    client.post(f"/results/{app_id}/edits/{edit_ids[0]}", json={"action": "accept"})
    r = client.post(f"/results/{app_id}/kit")
    assert "Cover letter" in r.text and "outdated" not in r.text.split("Cover letter")[0].split("role=\"tablist\"")[1]
    assert "Likely interview questions" in r.text and "Kubernetes?" in r.text and ">Gap<" in r.text
    res = client.post(f"/results/{app_id}/edits/{edit_ids[1]}", json={"action": "accept"}).json()
    assert res["kit_state"] == "outdated"
    assert "Your accepted changes have changed" in client.get(f"/results/{app_id}?tab=kit").text

    # Manual edit with an unverified claim is kept but warned about
    res = client.post(f"/results/{app_id}/edits/{edit_ids[0]}", json={"action": "edit", "text": "Led a team of 12 on Kubernetes"}).json()
    assert res["state"] == "accepted" and res["warnings"]

    # Preview restores personal info locally
    prev = client.get(f"/results/{app_id}/preview")
    assert "Jordan Rivera" in prev.text and "jordan.rivera@example.com" in prev.text and "[EMAIL]" not in prev.text

    # Exports re-parse with every employer, date and degree intact
    for fmt, name in (("pdf", "r.pdf"), ("docx", "r.docx")):
        r = client.get(f"/results/{app_id}/export/{fmt}")
        assert r.status_code == 200
        text = extract_text(name, r.content)
        for fact in ("Acme Analytics", "Brightline Labs", "Jan 2021", "Present", "Jun 2018", "Dec 2020",
                     "B.S. Computer Science", "University of Illinois", "2014", "2018",
                     "AWS Certified Cloud Practitioner", "Jordan Rivera", "Docker"):
            assert fact in text, f"{fact} missing from {fmt}"
        assert "Kubernetes" not in text.split("SKILLS")[-1]  # learn skill never added to Skills
    txt = client.get(f"/results/{app_id}/export/txt").text
    assert txt.startswith("Jordan Rivera")

    # Spacing toggle
    client.post(f"/results/{app_id}/spacing")
    assert 'aria-selected="true">Compact' in client.get(f"/results/{app_id}?tab=studio").text

    # Roadmap: must-have learn skills come first, with an interview tip
    roadmap = client.get(f"/results/{app_id}?tab=roadmap").text
    assert "Kubernetes" in roadmap and "Learn first" in roadmap and "In the interview" in roadmap

    # Saved applications: status and delete
    client.post(f"/applications/{app_id}/status", data={"status": "applied"})
    assert "applied" in client.get("/applications?status=applied").text
    client.post(f"/applications/{app_id}/delete")
    assert client.get(f"/analyze/{app_id}").status_code == 404


def test_pasted_resume_and_job_link(client):
    from tests.conftest import SAMPLE_RESUME
    r = client.post("/analyze", data={"job_text": SAMPLE_JOB, "resume_mode": "paste", "resume_paste": SAMPLE_RESUME,
                                      "job_url": "https://jobs.example.com/123"}, follow_redirects=False)
    assert r.status_code == 303
    app_id = int(r.headers["location"].split("/")[2])
    assert "Jordan Rivera" in client.get(f"/analyze/{app_id}/review").text
    client.post(f"/analyze/{app_id}/start", data={"name": "Jordan Rivera", "links": ""})
    assert "https://jobs.example.com/123" in client.get("/applications").text

    r = client.post("/analyze", data={"job_text": SAMPLE_JOB, "resume_mode": "paste", "resume_paste": "too short"})
    assert r.status_code == 422 and "too short" in r.text
    r = client.post("/analyze", data={"job_text": SAMPLE_JOB, "resume_mode": "paste", "resume_paste": SAMPLE_RESUME,
                                      "job_url": "javascript:alert(1)"})
    assert r.status_code == 422 and "http" in r.text


def test_master_resume(client, resume_pdf):
    r = client.post("/master-resume", files={"resume": ("master.pdf", resume_pdf)})
    assert "Master resume saved" in r.text
    r = client.post("/analyze", data={"job_text": SAMPLE_JOB, "use_master": "true"}, follow_redirects=False)
    assert r.status_code == 303
    r = client.post("/master-resume", files={"resume": ("bad.pdf", b"not a pdf")})
    assert "match a PDF" in r.text


def test_ai_never_sees_personal_info(client, resume_docx, monkeypatch):
    from app.services.ai import mock
    seen = []
    original_run = mock.MockProvider.run

    def spy(self, task, payload, schema):
        seen.append(str(payload))
        return original_run(self, task, payload, schema)

    monkeypatch.setattr(mock.MockProvider, "run", spy)
    app_id = start_analysis(client, resume_docx)
    client.post(f"/analyze/{app_id}/generate")
    client.post(f"/results/{app_id}/kit")
    blob = "\n".join(seen)
    assert seen
    for secret in ("Jordan", "Rivera", "jordan.rivera@example.com", "123-4567", "Elm Street", "linkedin.com"):
        assert secret not in blob, secret
