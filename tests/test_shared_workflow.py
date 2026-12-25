"""The shared workflow for every application: one evidence selection for both documents, role-type emphasis,
two letter examples, and the final check before handing back (fictional data)."""
import pytest

from app import drafting, final_check, scorecard, selection, tailoring
from app.bank import bank_profile
from app.schemas import JobOut
from tests.test_bank import FDE_JOB, LEAD_JOB, SDET_JOB, job, with_bank


def test_role_types_are_told_apart_by_title_and_work():
    names = {t: scorecard.family(t, "").name for t in (
        "QA Automation Engineer", "Senior Software Development Engineer in Test", "QA Lead", "QA Manager",
        "Forward Deployed Engineer", "Senior SDET, ML Evaluation", "Senior Automation Tester")}
    assert names["QA Automation Engineer"] == "qa_automation" and names["Senior Automation Tester"] == "qa_automation"
    assert names["Senior Software Development Engineer in Test"] == "sdet"
    assert names["QA Lead"] == "lead" and names["QA Manager"] == "manager"
    assert names["Forward Deployed Engineer"].startswith("fde") and names["Senior SDET, ML Evaluation"] == "ai_qa"


def test_one_evidence_selection_feeds_the_summary_and_the_letter():
    p = with_bank()
    plan = selection.plan(p, SDET_JOB)
    chosen = tailoring.evidence_priorities(p, SDET_JOB, plan)
    main = [e for e in chosen if e["main"]]
    assert main and all(e["match"] in ("direct", "transferable") and e["records"] for e in main)
    from app.bank import bank_profile
    facts = drafting.build_facts(bank_profile(p))           # as the letter sees your profile
    priorities, shown = drafting.letter_examples(p, SDET_JOB, facts, plan)
    assert priorities
    assert len(priorities) <= drafting.LETTER_EXAMPLES
    by_id = {f.id: f.text for f in facts}
    records = {r.id: r.text for r in p.experience_bank}
    first = [records[i] for i in main[0]["records"]]
    assert any(t in by_id[f] for f in priorities[0].fact_ids for t in first)     # the same records as the summary


def test_cover_letter_leads_with_matching_employment_before_personal_project():
    from app import cover_letter

    profile = with_bank()
    company = profile.experience[0].company
    facts = [drafting.Fact(id="F1", text="Project Search: Built a prototype that retrieved evidence from saved records."),
             drafting.Fact(id="F2", text=f"At {company} as Engineer: Validated distributed APIs and investigated deployment logs.")]
    priorities = [drafting.Priority(requirement="Retrieve evidence", fact_ids=["F1"]),
                  drafting.Priority(requirement="Validate deployed APIs", fact_ids=["F2"])]
    cards = cover_letter.story_cards(profile, FDE_JOB, facts, priorities)
    assert [card.facts[0].id for card in cards] == ["F2", "F1"]


def test_a_gap_in_the_screen_is_kept_as_missing_never_claimed():
    p = with_bank()
    posting = job("Senior SDET", "Required Qualifications:\nJava test automation frameworks\nRust services\n"
                  "Benefits\nGood.")
    plan = selection.plan(p, posting)
    chosen = tailoring.evidence_priorities(p, posting, plan)
    assert any(e["match"] == "missing" and "Rust" in e["ask"] for e in chosen)


def test_default_resume_writes_a_short_summary_from_the_selected_records(monkeypatch, client, fake_llm):
    import json

    monkeypatch.setattr(tailoring, "EXACT_LINES", True)
    monkeypatch.setattr(tailoring, "EXACT_SUMMARY", False)
    p = with_bank()
    client.put("/profile", json=p.model_dump(mode="json")).raise_for_status()
    data = SDET_JOB.model_dump(mode="json", exclude={"id", "created_at", "skills_source"})
    created = client.post("/jobs", json=data).raise_for_status().json()
    applied = client.post("/applications", json={"job_id": created["id"]}).raise_for_status().json()
    fake_llm.answer = {"sentences": [
        {"id": "T1", "text": "Uses REST Assured and JUnit 5 for reusable Java API tests across microservices "
                             "to improve uptime."},
        {"id": "T2", "text": "Owned Kubernetes upgrades across the entire company."},
    ]}
    response = client.post(f"/applications/{applied['id']}/drafts", json={"kind": "resume"})
    doc = response.raise_for_status().json()
    resume = json.loads(doc["content"])
    assert len(fake_llm.calls) == 1 and "EVIDENCE:" in fake_llm.calls[0]["user"]
    assert resume["summary_source"] == "composed"
    assert "Uses REST Assured and JUnit 5 for reusable Java API tests across microservices." in resume["summary"]
    assert "improve uptime" not in resume["summary"] and "entire company" not in resume["summary"]
    assert any(c["unsupported"] for c in doc["review"]["summary_checks"])
    assert all(not b["changed"] for role in resume["experience"] for b in role["bullets"])
    assert {"Java", "REST Assured", "Kubernetes"} <= set(resume["skills"])
    # skills this job doesn't ask for never join its lines; a short résumé lists them apart, at the end
    tailored = {s for g in resume["skill_groups"] if g["name"] != "Additional skills" for s in g["skills"]}
    assert not tailored & {"Ollama", "FastAPI"}
    assert all(g["name"] != "Skills" for g in resume["skill_groups"])


def test_professional_summary_uses_reserve_evidence_to_reach_six_printed_lines(monkeypatch, fake_llm):
    from app import linefit

    profile = with_bank()
    records = {r.id: r.text for r in profile.experience_bank}
    items = [("Frameworks", [records["CH01"]]), ("Deployments", [records["CH04"]]),
             (tailoring.RESERVE + "Data validation", [records["NB03"]]),
             (tailoring.RESERVE + "Test strategy", [records["NB01"]]),
             (tailoring.RESERVE + "Mentoring", [records["NB04"]])]

    def measure(_html, candidates):
        assert all(c["kind"] == "summary" for c in candidates)
        return {c["key"]: (1 + i + (i >= 4), 0) for i, c in enumerate(candidates)}

    monkeypatch.setattr(linefit, "browser_line_measure", measure)
    fake_llm.answer = {"sentences": []}
    checks = []
    summary, _, _, _ = tailoring.professional_summary(
        fake_llm, profile, SDET_JOB, items, set(), [profile.summary], checks)
    assert records["NB01"] in summary and records["NB04"] not in summary
    assert checks[-1]["decision"] == "left out after reaching six lines"


def test_letter_keeps_the_best_example_and_never_repeats_the_application_line(fake_llm):
    p = with_bank()
    facts = drafting.build_facts(bank_profile(p))
    priorities, _ = drafting.letter_examples(p, SDET_JOB, facts, selection.plan(p, SDET_JOB))
    assert "Kubernetes" in priorities[1].requirement
    fake_llm.answer = {
        "text": "I'm applying for the Senior SDET role at Example (fictional). Senior SDET at Example\n\n"
                "I’m applying for the Senior SDET role because I developed reusable Java API automation.\n\n"
                "I'd welcome the chance to discuss the role.",
        "fact_ids_used": priorities[0].fact_ids,
    }
    letter, _ = drafting.draft(fake_llm, p, SDET_JOB, "cover_letter")
    assert letter.lower().count("applying") == 1
    assert "Senior SDET at Example" not in letter
    assert "At Contoso Health, I developed reusable Java API automation" in letter
    assert "validated Kubernetes and Helm" in letter


def test_structured_letter_checks_each_story_against_its_own_records(fake_llm):
    p = with_bank()
    facts = {f.text.split(": ", 1)[-1]: f.id for f in drafting.build_facts(bank_profile(p))}
    records = {r.id: r.text for r in p.experience_bank}
    framework, deployment = facts[records["CH01"]], facts[records["CH04"]]
    fake_llm.answer = {
        "opening": "I am interested in the role's focus on API testing and test automation.",
        "examples": [
            {"id": "S1", "sentences": [
                {"text": "I developed reusable Java API automation for microservices using REST Assured and JUnit 5.",
                 "fact_ids": [framework]},
                {"text": "I improved coverage by 80 percent.", "fact_ids": [framework]},
            ]},
            {"id": "S2", "sentences": [
                {"text": "I validated Kubernetes and Helm upgrade paths and service readiness across cloud and edge.",
                 "fact_ids": [deployment]},
                {"text": "I led Kubernetes migrations.", "fact_ids": [framework]},
            ]},
        ],
        "closing": "I would welcome a conversation about Java API automation for this role.",
    }
    letter, review = drafting.draft(fake_llm, p, SDET_JOB, "cover_letter")
    assert review.method == "evidence_cover_letter_v2"
    assert len(letter.split("\n\n")) == 6 and len(review.stories) == 2
    assert "focus on API testing" in letter
    assert "REST Assured" in letter and "Kubernetes and Helm" in letter
    assert "80 percent" not in letter and "led Kubernetes migrations" not in letter
    assert len(review.removed) == 2


def test_a_work_example_is_not_repeated_across_letter_paragraphs():
    from app import cover_letter

    p = with_bank()
    facts = {f.text.split(": ", 1)[-1]: f for f in drafting.build_facts(bank_profile(p))}
    records = {r.id: r.text for r in p.experience_bank}
    framework, deployment = facts[records["CH01"]], facts[records["CH04"]]
    cards = [
        cover_letter.StoryCard(id="S1", requirement="API testing", facts=[framework]),
        cover_letter.StoryCard(id="S2", requirement="Kubernetes", facts=[deployment, framework]),
    ]
    repeated = cover_letter.StorySentence(
        text="At Contoso Health, I developed reusable Java API automation using REST Assured and JUnit 5.",
        fact_ids=[framework.id])
    answer = cover_letter.StoryDraft(examples=[
        cover_letter.StoryParagraph(id="S1", sentences=[repeated]),
        cover_letter.StoryParagraph(id="S2", sentences=[repeated]),
    ])
    letter, review = cover_letter.assemble(answer, cards, p, SDET_JOB)
    assert letter.count("REST Assured") == 1
    assert "validated Kubernetes and Helm" in letter
    assert review.final_check["problems"] == []


def test_a_sentence_saying_why_an_example_matters_needs_no_record():
    j = SDET_JOB
    assert drafting.is_relevance_sentence("That matters for a team whose release gates must stay deterministic.", j)
    assert not drafting.is_relevance_sentence("That matters because I cut release time by 40%.", j)   # a claim
    assert not drafting.is_relevance_sentence("I built the framework.", j)


@pytest.mark.parametrize("added_ids,expected_first", [(set(), "CH04"), ({"CH04"}, None)])
def test_the_final_check_fixes_what_a_recruiter_would_catch(added_ids, expected_first):
    p = with_bank()
    plan = selection.plan(p, SDET_JOB)
    resume = tailoring.TailoredResume(
        name="Fictional Person", headline=None, contact={}, summary="Built Java test automation (fictional). "
        "Built Java test automation (fictional). Write something with AI", summary_source="composed",
        skills=["REST Assured", "Oracle"], skill_groups=[{"name": "CI/CD", "skills": ["Jenkins", "Oracle"]},
                                                        {"name": "API testing", "skills": ["REST Assured", "Jenkins"]}],
        experience=[tailoring.Role(company=e.company, title=e.title, start_date=e.start_date, end_date=e.end_date,
                                   bullets=[], omitted=0) for e in p.experience],
        projects=[], education=[], certifications=[], achievements=[])
    first = resume.experience[0]
    first.bullets = [tailoring.Bullet(text="Write something with AI", original="x", changed=False),
                     tailoring.Bullet(text="Ran release suites. Fixed flaky tests.", original="x", changed=False),
                     tailoring.Bullet(text="Validated upgrades (fictional).", original="x", changed=False,
                                      source_id="CH04")]
    lead = [{"ask": "Kubernetes", "kind": "required", "match": "direct", "records": ["CH04"], "main": True}]
    report = final_check.check_resume(resume, p, SDET_JOB, lead, added_ids=added_ids)
    texts = [b.text for b in first.bullets]
    assert "Write something with AI" not in texts and first.bullets[0].source_id == expected_first
    assert "Ran release suites." in texts                                                     # one sentence
    assert resume.summary == "Built Java test automation (fictional)."                         # no repeat, no placeholder
    assert "Oracle" not in resume.skill_groups[0]["skills"]                                     # not a CI/CD tool
    assert report["first_third"]["record"] == "CH04"
    assert report["first_third"]["where"].endswith("bullet 2" if added_ids else "bullet 1")


def test_the_final_check_reads_the_letter_opening():
    p = with_bank()
    ok = "Dear Hiring Team,\n\nI'm applying for the Senior SDET role at Example.\n\nSincerely,\nFictional Person"
    bad = "Dear Hiring Team,\n\nI'm applying for this role.\n\nI built it. I built it.\n\nSincerely,\nFictional Person"
    posting = JobOut(**{**SDET_JOB.model_dump(), "company": "Example"})
    assert final_check.check_letter(ok, p, posting)["problems"] == []
    problems = final_check.check_letter(bad, p, posting)["problems"]
    assert any("does not name Example" in x for x in problems) and any("Said twice" in x for x in problems)
