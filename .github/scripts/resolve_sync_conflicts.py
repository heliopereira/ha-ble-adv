# ruff: noqa: INP001
"""Resolve apenas os conflitos conhecidos da sincronização com o upstream.

O script sai com código 0 somente quando todos os conflitos são reconhecidos e
resolvidos. Qualquer conflito diferente é deixado para revisão manual.
"""

from __future__ import annotations

import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

CONFLICT_RE = re.compile(
    r"^<<<<<<<[^\n]*\n(?P<ours>.*?)^=======\n(?P<theirs>.*?)^>>>>>>>[^\n]*\n",
    re.DOTALL | re.MULTILINE,
)
MARKER_RE = re.compile(r"^(<<<<<<<|=======|>>>>>>>)", re.MULTILINE)


def conflicted_files() -> list[str]:
    """Lista arquivos com conflitos não resolvidos no índice do Git."""
    result = subprocess.run(
        ["git", "diff", "--name-only", "--diff-filter=U"],  # noqa: S607
        check=True,
        capture_output=True,
        text=True,
    )
    return [line for line in result.stdout.splitlines() if line]


def replace_conflicts(text: str, resolver: Callable[[str, str], str]) -> str:
    """Substitui todos os blocos de conflito usando o resolvedor informado."""
    if not CONFLICT_RE.search(text):
        raise ValueError("o arquivo está em conflito, mas não contém marcadores de merge")

    def replace(match: re.Match[str]) -> str:
        return resolver(match.group("ours"), match.group("theirs"))

    resolved = CONFLICT_RE.sub(replace, text)
    if MARKER_RE.search(resolved):
        raise ValueError("restaram marcadores de conflito após a resolução")
    return resolved


def resolve_publish(ours: str, theirs: str) -> str:
    """Mantém o passo de release do fork e adota a versão da action do upstream."""
    our_lines = ours.splitlines()
    their_lines = theirs.splitlines()
    if len(our_lines) != len(their_lines):
        raise ValueError("o conflito do publish.yaml mudou de formato")

    resolved_lines: list[str] = []
    version_updated = False
    for our_line, their_line in zip(our_lines, their_lines, strict=True):
        if our_line == their_line:
            resolved_lines.append(our_line)
            continue

        our_content = our_line.strip()
        their_content = their_line.strip()
        our_name = our_content.removeprefix("- ").startswith("name:")
        their_name = their_content.removeprefix("- ").startswith("name:")
        if our_name and their_name:
            resolved_lines.append(our_line)
            continue

        our_action = re.fullmatch(r"uses:\s*softprops/action-gh-release@\S+", our_content)
        their_action = re.fullmatch(r"uses:\s*softprops/action-gh-release@\S+", their_content)
        if our_action and their_action:
            resolved_lines.append(their_line)
            version_updated = True
            continue

        raise ValueError("o conflito do publish.yaml contém alterações desconhecidas")

    if not version_updated:
        raise ValueError("o conflito do publish.yaml não altera a versão da action")
    return "\n".join(resolved_lines) + "\n"


def resolve_fan(ours: str, theirs: str) -> str:
    """Combina FAN_BASE_FEATURES do upstream com os presets de velocidade do fork."""
    our_lines = [line.strip() for line in ours.splitlines() if line.strip()]
    their_lines = [line.strip() for line in theirs.splitlines() if line.strip()]

    expected_theirs = {
        "features = FAN_BASE_FEATURES",
        "presets = options.get(CONF_PRESETS, [])",
    }
    required_ours = {
        "presets = list(options.get(CONF_PRESETS, []))",
        "speed_count = int(options[CONF_TYPE][:-5])",
        "speed_presets = get_speed_presets(options, speed_count)",
    }
    if len(their_lines) != 2 or set(their_lines) != expected_theirs:
        raise ValueError("o conflito do fan.py mudou no lado do upstream")
    if not required_ours.issubset(our_lines):
        raise ValueError("o conflito do fan.py mudou no lado do fork")

    resolved = re.sub(
        r"features = FanEntityFeature\.TURN_ON \| FanEntityFeature\.TURN_OFF \| FanEntityFeature\.SET_SPEED",
        "features = FAN_BASE_FEATURES",
        ours,
    )
    if "features = FAN_BASE_FEATURES" not in resolved:
        raise ValueError("não foi possível aplicar FAN_BASE_FEATURES no fan.py")
    return resolved


RESOLVERS: dict[str, Callable[[str, str], str]] = {
    ".github/workflows/publish.yaml": resolve_publish,
    "custom_components/ble_adv/fan.py": resolve_fan,
}


def main() -> int:
    """Resolve os conflitos suportados e retorna o código de saída."""
    files = conflicted_files()
    if not files:
        sys.stdout.write("Nenhum conflito para resolver.\n")
        return 0

    resolved_files: dict[Path, str] = {}
    for filename in files:
        resolver = RESOLVERS.get(filename)
        if resolver is None:
            sys.stderr.write(f"Conflito não suportado: {filename}\n")
            return 1
        try:
            path = Path(filename)
            resolved_files[path] = replace_conflicts(path.read_text(encoding="utf-8"), resolver)
        except (OSError, ValueError) as err:
            sys.stderr.write(f"Não foi possível resolver {filename}: {err}\n")
            return 1

    for path, content in resolved_files.items():
        path.write_text(content, encoding="utf-8")
        sys.stdout.write(f"Conflito resolvido automaticamente: {path}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
