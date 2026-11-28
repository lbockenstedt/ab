"""Language-aware AST decomposition engine for codebase audits.

Slices Python repositories into bounded, semantically coherent code slices
(~1,000 to ~3,000 tokens) with import headers and module context.
"""

import ast
import hashlib
import os
from dataclasses import dataclass
from typing import List, Optional


@dataclass
class CodeSlice:
    repo: str
    file_path: str
    slice_id: str
    start_line: int
    end_line: int
    slice_type: str  # "function", "class", "method_group", "helpers_group", "module"
    name: str
    content: str
    code_hash: str
    token_estimate: int


def get_code_hash(code_content: str) -> str:
    normalized = "\n".join(line.rstrip() for line in code_content.strip().splitlines() if line.strip())
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16]


def extract_header_context(source_code: str, tree: ast.AST) -> str:
    """Extracts top-of-file imports and module-level constants."""
    lines = source_code.splitlines()
    header_lines = []

    for node in tree.body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            start = node.lineno - 1
            end = getattr(node, "end_lineno", node.lineno)
            header_lines.extend(lines[start:end])
        elif isinstance(node, ast.Assign):
            if node.lineno <= 50 and getattr(node, "end_lineno", node.lineno) - node.lineno < 5:
                start = node.lineno - 1
                end = getattr(node, "end_lineno", node.lineno)
                header_lines.extend(lines[start:end])

    if not header_lines:
        return ""
    return "# --- Module Context & Imports ---\n" + "\n".join(header_lines) + "\n# -------------------------------\n\n"


def slice_python_file(repo_name: str, file_path: str, repo_root: str, max_lines_per_slice: int = 250) -> List[CodeSlice]:
    """Parses a Python file and produces structured, bounded slices."""
    rel_path = os.path.relpath(file_path, repo_root)
    with open(file_path, "r", encoding="utf-8", errors="replace") as f:
        source_code = f.read()

    lines = source_code.splitlines()
    total_lines = len(lines)
    if total_lines == 0:
        return []

    try:
        tree = ast.parse(source_code, filename=file_path)
    except SyntaxError:
        return [CodeSlice(
            repo=repo_name,
            file_path=rel_path,
            slice_id=f"{rel_path}::raw",
            start_line=1,
            end_line=total_lines,
            slice_type="module",
            name=os.path.basename(file_path),
            content=source_code,
            code_hash=get_code_hash(source_code),
            token_estimate=len(source_code) // 4
        )]

    header_context = extract_header_context(source_code, tree)
    slices: List[CodeSlice] = []

    pending_funcs: List[ast.AST] = []
    pending_lines = 0

    def flush_pending_funcs():
        nonlocal pending_funcs, pending_lines
        if not pending_funcs:
            return
        start = pending_funcs[0].lineno
        end = getattr(pending_funcs[-1], "end_lineno", total_lines)
        group_code = "\n".join(lines[start - 1:end])
        names = [getattr(f, "name", "anonymous") for f in pending_funcs]
        group_name = f"{names[0]}..{names[-1]} ({len(names)} funcs)" if len(names) > 1 else names[0]
        slice_id = f"{rel_path}::{names[0]}_group" if len(names) > 1 else f"{rel_path}::{names[0]}"

        slices.append(CodeSlice(
            repo=repo_name,
            file_path=rel_path,
            slice_id=slice_id,
            start_line=start,
            end_line=end,
            slice_type="helpers_group" if len(names) > 1 else "function",
            name=group_name,
            content=header_context + group_code,
            code_hash=get_code_hash(group_code),
            token_estimate=len(header_context + group_code) // 4
        ))
        pending_funcs = []
        pending_lines = 0

    for node in tree.body:
        if not hasattr(node, "lineno"):
            continue

        start_line = node.lineno
        end_line = getattr(node, "end_lineno", total_lines)
        node_lines = end_line - start_line + 1

        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if node_lines > max_lines_per_slice:
                flush_pending_funcs()
                func_code = "\n".join(lines[start_line - 1:end_line])
                slices.append(CodeSlice(
                    repo=repo_name,
                    file_path=rel_path,
                    slice_id=f"{rel_path}::{node.name}",
                    start_line=start_line,
                    end_line=end_line,
                    slice_type="function",
                    name=node.name,
                    content=header_context + func_code,
                    code_hash=get_code_hash(func_code),
                    token_estimate=len(header_context + func_code) // 4
                ))
            elif pending_lines + node_lines > max_lines_per_slice:
                flush_pending_funcs()
                pending_funcs.append(node)
                pending_lines = node_lines
            else:
                pending_funcs.append(node)
                pending_lines += node_lines

        elif isinstance(node, ast.ClassDef):
            flush_pending_funcs()
            if node_lines <= max_lines_per_slice:
                class_code = "\n".join(lines[start_line - 1:end_line])
                slices.append(CodeSlice(
                    repo=repo_name,
                    file_path=rel_path,
                    slice_id=f"{rel_path}::{node.name}",
                    start_line=start_line,
                    end_line=end_line,
                    slice_type="class",
                    name=node.name,
                    content=header_context + class_code,
                    code_hash=get_code_hash(class_code),
                    token_estimate=len(header_context + class_code) // 4
                ))
            else:
                # Sub-slice large classes by method batches
                current_batch: List[ast.AST] = []
                current_lines = 0

                def flush_class_batch():
                    nonlocal current_batch, current_lines
                    if not current_batch:
                        return
                    b_start = current_batch[0].lineno
                    b_end = getattr(current_batch[-1], "end_lineno", end_line)
                    b_code = "\n".join(lines[b_start - 1:b_end])
                    m_names = [getattr(m, "name", "method") for m in current_batch]
                    m_label = f"{node.name}.{m_names[0]}..{m_names[-1]}" if len(m_names) > 1 else f"{node.name}.{m_names[0]}"
                    class_prefix = f"# Class Context: {node.name}\n"

                    slices.append(CodeSlice(
                        repo=repo_name,
                        file_path=rel_path,
                        slice_id=f"{rel_path}::{node.name}::{m_names[0]}",
                        start_line=b_start,
                        end_line=b_end,
                        slice_type="method_group",
                        name=m_label,
                        content=header_context + class_prefix + b_code,
                        code_hash=get_code_hash(b_code),
                        token_estimate=len(header_context + class_prefix + b_code) // 4
                    ))
                    current_batch = []
                    current_lines = 0

                for sub in node.body:
                    if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        sub_len = getattr(sub, "end_lineno", sub.lineno) - sub.lineno + 1
                        if current_lines + sub_len > max_lines_per_slice and current_batch:
                            flush_class_batch()
                        current_batch.append(sub)
                        current_lines += sub_len

                flush_class_batch()

    flush_pending_funcs()

    if not slices and total_lines > 0:
        slices.append(CodeSlice(
            repo=repo_name,
            file_path=rel_path,
            slice_id=f"{rel_path}::module",
            start_line=1,
            end_line=total_lines,
            slice_type="module",
            name=os.path.basename(file_path),
            content=source_code,
            code_hash=get_code_hash(source_code),
            token_estimate=len(source_code) // 4
        ))

    return slices


def slice_repository(repo_path: str, max_lines_per_slice: int = 250) -> List[CodeSlice]:
    """Slices all Python source files in a repository's src/ directory."""
    repo_name = os.path.basename(os.path.abspath(repo_path))
    scan_roots = []
    if os.path.exists(os.path.join(repo_path, "core", "src")):
        scan_roots.append(os.path.join(repo_path, "core", "src"))
    if os.path.exists(os.path.join(repo_path, "src")):
        scan_roots.append(os.path.join(repo_path, "src"))
    if os.path.exists(os.path.join(repo_path, "agent", "src")):
        scan_roots.append(os.path.join(repo_path, "agent", "src"))
    if os.path.exists(os.path.join(repo_path, "app")):
        scan_roots.append(os.path.join(repo_path, "app"))

    if not scan_roots:
        scan_roots = [repo_path]

    all_slices: List[CodeSlice] = []
    for root_dir in scan_roots:
        for root, _, files in os.walk(root_dir):
            if any(skip in root for skip in [".git", "__pycache__", "venv", ".pytest_cache", "site-packages", ".wt-", "/tests"]):
                continue
            for file in sorted(files):
                if file.endswith(".py"):
                    full_path = os.path.join(root, file)
                    slices = slice_python_file(repo_name, full_path, repo_path, max_lines_per_slice=max_lines_per_slice)
                    all_slices.extend(slices)

    return all_slices
