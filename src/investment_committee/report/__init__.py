"""Report renderers: Rich terminal, Markdown, self-contained HTML, and JSON."""

from investment_committee.report.html import render_html_report
from investment_committee.report.markdown import render_markdown_report
from investment_committee.report.terminal import render_terminal_report

__all__ = [
    "render_html_report",
    "render_markdown_report",
    "render_terminal_report",
]
