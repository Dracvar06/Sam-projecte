import html
import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class Issue:
    code: str
    message: str
    severity: str = "warning"
    block_key: str | None = None


@dataclass
class Diagnostics:
    issues: list[Issue] = field(default_factory=list)
    metrics: dict[str, float | int | str] = field(default_factory=dict)

    def add(
        self,
        code: str,
        message: str,
        *,
        block_key: str | None = None,
        severity: str = "warning",
    ) -> None:
        self.issues.append(
            Issue(code=code, message=message, severity=severity, block_key=block_key)
        )

    def set_metric(self, key: str, value: float | int | str) -> None:
        self.metrics[key] = value

    def to_dict(self) -> dict[str, Any]:
        return {
            "metrics": self.metrics,
            "issue_count": len(self.issues),
            "issues": [asdict(issue) for issue in self.issues],
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "Diagnostics":
        metrics = {
            str(key): value
            for key, value in payload.get("metrics", {}).items()
            if isinstance(value, (float, int, str))
        }
        issues = [
            Issue(
                code=str(item.get("code", "")),
                message=str(item.get("message", "")),
                severity=str(item.get("severity", "warning")),
                block_key=(str(item["block_key"]) if item.get("block_key") is not None else None),
            )
            for item in payload.get("issues", [])
            if isinstance(item, dict)
        ]
        return cls(issues=issues, metrics=metrics)

    def write_json(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")

    def write_html(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        metric_rows = "".join(
            f"<tr><th>{html.escape(str(key))}</th><td>{html.escape(str(value))}</td></tr>"
            for key, value in self.metrics.items()
        )
        issue_rows = "".join(
            "<tr>"
            f"<td>{html.escape(issue.severity)}</td>"
            f"<td>{html.escape(issue.code)}</td>"
            f"<td>{html.escape(issue.block_key or '')}</td>"
            f"<td>{html.escape(issue.message)}</td>"
            "</tr>"
            for issue in self.issues
        )
        document = f"""<!doctype html>
<html lang="ca">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Diagnostics de l’Eixample</title>
<style>
body{{font-family:Arial,sans-serif;max-width:1100px;margin:2rem auto;padding:0 1rem;color:#222}}
table{{border-collapse:collapse;width:100%;margin-bottom:2rem}}
th,td{{border:1px solid #ccc;padding:.45rem;text-align:left;vertical-align:top}}
th{{background:#f2f2f2}}
</style>
</head>
<body>
<h1>Diagnostics del mapa de l’Eixample</h1>
<p>{len(self.issues)} incidències registrades.</p>
<table><tbody>{metric_rows}</tbody></table>
<table>
<thead><tr><th>Gravetat</th><th>Codi</th><th>Illa</th><th>Missatge</th></tr></thead>
<tbody>{issue_rows}</tbody>
</table>
</body>
</html>
"""
        path.write_text(document, encoding="utf-8")
