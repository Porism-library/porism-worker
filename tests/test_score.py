import json

from theon import costs, score

KEY = r"""
\begin{document}
%% -----File: 016.png---Folio 8-------
If $\phi \cgt x$, it is clear that
\[
\phi\{\phi(x)\} / \phi(x) \to \infty,
\]
and $f \ceqq x^{\alpha}$ for $\alpha \geq \dfrac{1}{2}$. He paid \$5.

A stray $ sign here must not spoil the next paragraph.

%% -----File: 017.png---Folio 9-------
Then $u_{n} \cleq n^{-1-\alpha}$ and \DPtypo{$x \clt y$}{$x \cgt y$}.
\end{document}
"""
MAP = "\\cgt = \\succ\n\\clt = \\prec\n\\ceqq = \\asympbar\n\\cleq = \\preccurlyeq\n\\geq = \\geqslant  # slanted\n"
GOOD = """<chapter xml:id="ch2"><!-- page 8 (PDF 22): begins mid-page --><p><m>\\phi \\succ x</m>
<md>\\phi\\{\\phi(x)\\}/\\phi(x) \\rightarrow \\infty,</md> <m>f \\asympbar x^\\alpha</m>,
<m>\\alpha \\geqslant \\frac{1}{2}</m></p><!-- page 9 (PDF 23) --><p><m>u_n \\preccurlyeq n^{-1-\\alpha}</m>,
<m>x \\prec y</m></p></chapter>"""


def test_two_editions_of_the_same_page_agree_whatever_their_spelling():
    key = score.tex_math(KEY)
    assert [p for p, _ in key] == ["8", "8", "8", "8", "9", "9"]
    s = score.score_entry(GOOD, "8-9", key, score.load_map(MAP))
    assert s.symbol_differences == [] and s.agreement == 1.0


def test_a_look_alike_read_wrong_is_a_symbol_difference_on_its_page():
    bad = GOOD.replace("x^\\alpha", "x^a").replace("u_n \\preccurlyeq", "u_n \\succcurlyeq")
    s = score.score_entry(bad, "8-9", score.tex_math(KEY), score.load_map(MAP))
    assert [(d["page"], d["key"], d["transcription"]) for d in s.symbol_differences] == [
        ("8", "\\alpha", "a"), ("9", "\\preccurlyeq", "\\succcurlyeq")]
    accepted = score.load_accepted("ch2 | 9 | \\preccurlyeq | \\succcurlyeq | 1 | the scan agrees with us\n")
    scores = {"ch2": s}
    assert score.drop_accepted(scores, accepted) == 1 and len(scores["ch2"].symbol_differences) == 1


def test_only_the_entrys_own_pages_of_the_key_are_compared():
    s = score.score_entry(GOOD.split("<!-- page 9")[0] + "</p></chapter>", "8", score.tex_math(KEY), score.load_map(MAP))
    assert s.symbol_differences == [] and s.agreement == 1.0


def test_cost_summary_reads_a_claude_log(tmp_path):
    log = tmp_path / "run.jsonl"
    use = lambda **inp: {"type": "assistant", "message": {"usage": {"cache_read_input_tokens": 9000, "input_tokens": 10},
                         "content": [{"type": "tool_use", "name": "x", "input": inp}]}}
    log.write_text("\n".join(json.dumps(e) for e in [
        use(command="./scan zoom 5 0 0 100 100 a"), use(command="./scan zoom 5 0 0 100 100 b"),
        use(command="./scan sheet 1 20 s"), use(file_path="transcription/pages/page-05.png"),
        {"type": "result", "num_turns": 4, "total_cost_usd": 1.5,
         "usage": {"cache_read_input_tokens": 36000, "output_tokens": 2000}}]) + "\nnot json\n")
    r = costs.summarize(log)
    assert (r["zooms"], r["sheets"], r["images_read"], r["turns"], r["cache_read"], r["peak_context"]) == (2, 1, 1, 4, 36000, 9010)
    assert "$1.50" in costs.table([r])


def test_cost_summary_reads_a_codex_log(tmp_path):
    log = tmp_path / "review-codex.jsonl"
    log.write_text("Reading additional input from stdin. Close stdin to start the turn.\n" + "\n".join(json.dumps(e) for e in [
        {"type": "thread.started"},
        {"type": "item.completed", "item": {"type": "command_execution", "command": "./scan zoom 5 0 0 300 80 a"}},
        {"type": "item.completed", "item": {"type": "command_execution", "command": "./scan pagetext 5 6"}},
        {"type": "item.completed", "item": {"type": "agent_message", "text": "done"}},
        {"type": "turn.completed", "usage": {"input_tokens": 928156, "cached_input_tokens": 864768,
                                              "cache_write_input_tokens": 0, "output_tokens": 4132,
                                              "reasoning_output_tokens": 1274}},
    ]) + "\n")
    r = costs.summarize(log)
    assert (r["cache_read"], r["input"], r["output"], r["zooms"], r["pagetext"]) == (864768, 63388, 4132, 1, 1)
    assert r["cost_usd"] is None and r["turns"] is None
    assert "1 run(s) report tokens but no price" in costs.table([r])
