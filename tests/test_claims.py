"""The same cases as the catalog's test/claims.test.mjs, plus a few more."""
from datetime import datetime, timedelta, timezone

from theon.claims import ClaimState, bot_state, keeps_failing, parse_command, parse_time, replay

T0 = datetime(2027, 1, 1, tzinfo=timezone.utc)


def at(h):
    return (T0 + timedelta(hours=h)).isoformat().replace("+00:00", "Z")


def c(user, body, h):
    return {"user": user, "body": body, "created_at": at(h)}


def test_first_claim_wins_even_if_listed_out_of_order():
    state, log = replay([c("bob", "/claim", 0.01), c("ann", "/claim", 0)], T0 + timedelta(hours=1))
    assert state.by == "ann"
    assert log[1]["result"].startswith("refused")


def test_lease_lapses_after_48_hours():
    state, _ = replay([c("ann", "/claim", 0)], T0 + timedelta(hours=49))
    assert state.status == "open"


def test_later_claim_after_lapse():
    state, _ = replay([c("ann", "/claim", 0), c("bob", "/claim", 50)], T0 + timedelta(hours=51))
    assert (state.status, state.by) == ("claimed", "bob")


def test_renew_extends_only_for_holder():
    state, log = replay([c("ann", "/claim", 0), c("bob", "/renew", 1), c("ann", "/renew", 40)],
                        T0 + timedelta(hours=60))
    assert state.status == "claimed" and parse_time(state.expires) == T0 + timedelta(hours=88)
    assert log[1]["result"] == "refused: not the holder"


def test_release_keeps_note():
    state, _ = replay([c("ann", "/claim", 0), c("ann", "/release ran out of usage; branch survey/x", 2)],
                      T0 + timedelta(hours=3))
    assert state.status == "open" and state.note.startswith("ran out")


def test_submit_needs_pr_link():
    s1, log = replay([c("ann", "/claim", 0), c("ann", "/submit soon", 1)], T0 + timedelta(hours=2))
    assert s1.status == "claimed" and log[-1]["result"] == "refused: no pull request link"
    url = "https://github.com/porism-library/porism-catalog/pull/12"
    s2, _ = replay([c("ann", "/claim", 0), c("ann", f"/submit {url}\n\nchecks: ok", 1)], T0 + timedelta(hours=100))
    assert (s2.status, s2.pr, s2.expires) == ("submitted", url, None)


def test_command_must_start_a_line():
    assert parse_command("please /claim") is None
    assert parse_command("Taking this.\n/claim") == ("claim", "")


def test_bot_state_reads_status_comment():
    body = ('<!-- porism-claim-status -->\n**Claimed by @ann**\n'
            '<!-- porism-state {"status":"claimed","by":"ann","since":"x","expires":"y","pr":null,"note":null} -->')
    got = bot_state([{"is_bot": True, "body": body, "updated_at": "z"}])
    assert got == (ClaimState("claimed", "ann", "x", "y", None, None), "z")
    assert bot_state([{"is_bot": False, "body": body, "updated_at": "z"}]) is None


def test_an_edited_comment_counts_from_its_edit():
    from theon.claims import replay
    t = lambda h: f"2027-01-01T{h:02d}:00:00Z"
    edited = {"user": "bob", "body": "/claim", "created_at": t(0), "updated_at": t(2)}
    ann = {"user": "ann", "body": "/claim", "created_at": t(1), "updated_at": t(1)}
    state, _ = replay([edited, ann], now=__import__("datetime").datetime(2027, 1, 1, 3, tzinfo=__import__("datetime").timezone.utc))
    assert state.by == "ann"


def test_only_listed_reviewers_can_claim_a_review_job():
    from theon.claims import claim_rule, replay, NOT_A_REVIEWER
    comments = [{"user": "stranger", "body": "/claim", "created_at": "2026-12-20T12:00:00Z"},
                {"user": "Reviewer", "body": "/claim", "created_at": "2026-12-20T12:01:00Z"}]
    now = datetime(2026, 12, 20, 12, 2, tzinfo=timezone.utc)
    state, log = replay(comments, now, can_claim=claim_rule("review", ["reviewer"]))
    assert state.by == "Reviewer" and log[0]["result"] == NOT_A_REVIEWER
    assert claim_rule("entry", ["reviewer"]) is None
    assert claim_rule("review", None) is None          # catalog without reviewers.yml
    assert replay(comments, now)[0].by == "stranger"


def test_a_job_that_fails_the_same_check_three_times_in_a_row_is_noticed():
    def fail(h, n=37):
        return c("ann", f"/release errata failed its checks:\n- only {n}% of the words are in the transcription", h)
    assert keeps_failing([fail(1), fail(2)], None) is None
    assert keeps_failing([fail(1), fail(2, 36), fail(3)], None) == "only 37% of the words are in the transcription"
    # a newer worker may have put the check right: failures before it was made do not count
    assert keeps_failing([fail(1), fail(2), fail(3)], T0 + timedelta(hours=1.5)) is None
    # another failure, another reason to stop, or work handed in, in between
    other = c("bob", "/release errata failed its checks:\n- not valid", 2.5)
    assert keeps_failing([fail(1), fail(2), other, fail(3)], None) is None
    assert keeps_failing([fail(1), fail(2), c("bob", "/release Stopped by the volunteer", 2.5), fail(3)], None) is None
    assert keeps_failing([fail(1), fail(2), c("bob", "/submit https://github.com/a/b/pull/1", 2.5), fail(3)], None) is None
