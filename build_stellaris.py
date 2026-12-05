#!/usr/bin/env python3
"""
Stellaris Paradox Script Auto-Extractor (Clausewitz AST -> Graph JSON)
Reads native Stellaris common/ + localisation/ files directly with ZERO hardcoded game rules.
Extracts:
  - Technologies (area, tier, subcategory, cost, weight, AND/OR prerequisites, modifiers/effects,
    feature_flags, prereqfor_desc, potential, weight_modifier factor=0 locks & multipliers)
  - Ascension Perks (AND/OR tech prereqs, mutual exclusions, effects, potential/possible)
  - Buildings (unlocking tech prereqs, upgrades, produces/upkeep resources)
  - Official Simplified Chinese localisation (names, descriptions, modifiers, categories)
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import shutil
from pathlib import Path
from typing import Any


TOKEN_RE = re.compile(
    r'\s*(?:'
    r'#[^\n]*|'
    r'"(?:\\.|[^"\\])*"|'
    r'[{}]|'
    r'>=|<=|!=|==|[=<>]|'
    r'[^\s{}="<>!#]+'
    r')'
)


def tokenize(text: str) -> list[str]:
    tokens: list[str] = []
    pos = 0
    n = len(text)
    while pos < n:
        m = TOKEN_RE.match(text, pos)
        if not m:
            pos += 1
            continue
        pos = m.end()
        tok = m.group(0).strip()
        if not tok or tok.startswith('#'):
            continue
        tokens.append(tok)
    return tokens


def unquote(s: str) -> str:
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        return s[1:-1]
    return s


def parse_block(tokens: list[str], idx: int = 0) -> tuple[list[Any], int]:
    items: list[Any] = []
    n = len(tokens)
    while idx < n:
        tok = tokens[idx]
        if tok == '}':
            return items, idx + 1
        if idx + 1 < n and tokens[idx + 1] in ('=', '>', '<', '>=', '<=', '!=', '=='):
            key = unquote(tok)
            op = tokens[idx + 1]
            idx += 2
            if idx < n and tokens[idx] == '{':
                val, idx = parse_block(tokens, idx + 1)
                items.append(('kv', key, op, val))
            elif idx < n:
                items.append(('kv', key, op, unquote(tokens[idx])))
                idx += 1
        elif tok == '{':
            val, idx = parse_block(tokens, idx + 1)
            items.append(('val', val))
        else:
            items.append(('val', unquote(tok)))
            idx += 1
    return items, idx


def parse_file(path: Path) -> list[Any]:
    text = path.read_text(encoding='utf-8-sig', errors='replace')
    tokens = tokenize(text)
    items, _ = parse_block(tokens, 0)
    return items


def get_first(block: list[Any], key: str, default: Any = None) -> Any:
    for it in block:
        if it[0] == 'kv' and it[1] == key:
            return it[3]
    return default


def get_all(block: list[Any], key: str) -> list[Any]:
    return [it[3] for it in block if it[0] == 'kv' and it[1] == key]


def get_bare_list(block: Any) -> list[str]:
    if not isinstance(block, list):
        return []
    return [it[1] for it in block if it[0] == 'val' and isinstance(it[1], str)]


def parse_prerequisites_block(block: Any) -> tuple[list[str], list[list[str]]]:
    and_list: list[str] = []
    or_groups: list[list[str]] = []
    if not isinstance(block, list):
        return and_list, or_groups
    for it in block:
        if it[0] == 'val' and isinstance(it[1], str):
            if it[1] not in and_list:
                and_list.append(it[1])
        elif it[0] == 'kv' and it[1] == 'OR' and isinstance(it[3], list):
            grp = [sub[1] for sub in it[3] if sub[0] == 'val' and isinstance(sub[1], str)]
            if grp:
                or_groups.append(grp)
    return and_list, or_groups


def resolve_num(val: Any, variables: dict[str, float]) -> float | None:
    if val is None or isinstance(val, list):
        return None
    s = str(val).strip()
    if s.startswith('@'):
        return variables.get(s)
    try:
        return float(s)
    except ValueError:
        return None


CONCISE_TRIGGER_KEYS = {
    'is_nomadic', 'country_uses_bio_ships',
    'is_materialist', 'is_spiritualist', 'is_militarist', 'is_pacifist',
    'is_xenophile', 'is_xenophobe', 'is_egalitarian', 'is_authoritarian',
    'is_gestalt', 'is_machine_empire', 'is_hive_empire', 'is_megacorp',
    'is_regular_empire', 'is_individual_machine', 'is_homicidal',
    'is_cyborg_empire', 'is_synthetic_empire', 'is_psionic_empire',
    'is_wilderness_empire', 'is_ai', 'has_federation', 'is_overlord',
    'is_subject', 'is_galactic_emperor', 'is_galactic_custodian',
    'has_crisis_level', 'is_crisis_faction', 'is_fallen_empire',
    'has_total_war_cb', 'is_at_war', 'is_specialist_subject',
    'has_utopia', 'has_apocalypse', 'has_megacorp', 'has_federations',
    'has_nemesis', 'has_overlord', 'has_paragons', 'has_astral_planes',
    'has_machine_age', 'has_cosmic_storms', 'has_grand_archive',
    'has_biogenesis', 'has_ancrel', 'has_leviathans', 'has_synthetic_dawn',
    'has_toxoids', 'has_aquatics', 'has_necroids', 'has_lithoids',
    'has_humanoids', 'has_plantoids', 'has_shroud_dlc',
    'has_first_contact_dlc', 'has_ancient_relics_dlc', 'has_distant_stars_dlc',
    'has_overlord_dlc', 'has_force_of_will_dlc', 'has_infernals', 'has_distar',
    'has_biogenesis_dlc', 'has_paragon_dlc', 'has_megacorp_dlc',
    'has_federations_dlc', 'has_apocalypse_dlc', 'has_astral_planes_dlc',
    'has_cosmic_storms_dlc', 'has_machine_age_dlc', 'has_grand_archive_dlc',
}

_SUMMARY_LEAF_KEYS = {
    'has_ascension_perk', 'has_civic', 'has_valid_civic', 'has_origin',
    'has_ethic', 'has_authority', 'has_technology', 'has_tradition',
    'host_has_dlc', 'is_planet_class', 'has_megastructure', 'has_trait',
}


def _count_expr_leaves(expr: Any) -> int:
    if isinstance(expr, str):
        return 1
    if isinstance(expr, list):
        return sum(_count_expr_leaves(x) for x in expr)
    if isinstance(expr, dict):
        return sum(_count_expr_leaves(v) for v in expr.values())
    return 0


def _extract_concise_trigger_summary(block: list[Any]) -> list[Any] | None:
    """For oversized scripted_triggers, prefer custom_tooltip text or key leaf triggers."""
    for it in block:
        if it[0] == 'kv' and it[1] == 'custom_tooltip' and isinstance(it[3], list):
            txt = get_first(it[3], 'text') or get_first(it[3], 'fail_text')
            if isinstance(txt, str) and txt.strip():
                return [txt.strip()]
    picked: list[str] = []
    seen_p: set[str] = set()

    def _walk_blk(blk: list[Any], d: int = 0) -> None:
        if d > 3 or len(picked) >= 6:
            return
        for it in blk:
            if it[0] != 'kv':
                continue
            kk, oo, vv = it[1], it[2], it[3]
            if isinstance(vv, str):
                if kk in _SUMMARY_LEAF_KEYS or kk in CONCISE_TRIGGER_KEYS or kk.endswith('_dlc'):
                    s = f'{kk}={vv}' if oo == '=' else f'{kk} {oo} {vv}'
                    if s not in seen_p:
                        seen_p.add(s)
                        picked.append(s)
            elif isinstance(vv, list):
                _walk_blk(vv, d + 1)

    _walk_blk(block)
    if picked:
        return [{'OR': picked}] if len(picked) > 1 else picked
    return None


def ast_to_expr(
    block: Any,
    depth: int = 0,
    scripted_triggers: dict[str, list[Any]] | None = None,
    inline_loader: Any = None,
    seen_triggers: frozenset[str] = frozenset(),
) -> Any:
    if not isinstance(block, list):
        return str(block)
    if depth > 6:
        return '...'
    out = []
    for it in block:
        if it[0] == 'kv':
            k, op, v = it[1], it[2], it[3]
            if k in ('fail_text', 'success_text', 'text', 'factor', 'add', 'mult') and isinstance(v, str):
                continue
            if k == 'inline_script' and inline_loader is not None and depth <= 4:
                expanded_is = inline_loader.resolve(v)
                if expanded_is:
                    sub_is = ast_to_expr(expanded_is, depth + 1, scripted_triggers, inline_loader, seen_triggers)
                    if isinstance(sub_is, list):
                        out.extend(sub_is)
                    elif sub_is:
                        out.append(sub_is)
                continue
            if k == 'custom_tooltip' and isinstance(v, list):
                sub = ast_to_expr(v, depth + 1, scripted_triggers, inline_loader, seen_triggers)
                if isinstance(sub, list):
                    out.extend(sub)
                else:
                    out.append(sub)
                continue
            # Auto-expand non-concise scripted_triggers (e.g. has_galactic_wonders, is_eager_explorer_empire)
            if (
                scripted_triggers
                and isinstance(v, str)
                and v.lower() in ('yes', 'no')
                and k in scripted_triggers
                and k not in CONCISE_TRIGGER_KEYS
                and not k.endswith('_dlc')
                and k not in seen_triggers
                and depth <= 4
            ):
                st_body = scripted_triggers[k]
                expanded = ast_to_expr(
                    st_body,
                    depth + 1,
                    scripted_triggers,
                    inline_loader,
                    seen_triggers | {k},
                )
                if isinstance(expanded, list) and expanded:
                    if _count_expr_leaves(expanded) > 16:
                        summary = _extract_concise_trigger_summary(st_body)
                        if summary:
                            expanded = summary
                    if v.lower() == 'no':
                        out.append({'NOT': expanded})
                    else:
                        out.extend(expanded)
                    continue
            if isinstance(v, list):
                out.append({k: ast_to_expr(v, depth + 1, scripted_triggers, inline_loader, seen_triggers)})
            else:
                out.append(f'{k} {op} {v}' if op != '=' else f'{k}={v}')
        elif it[0] == 'val':
            out.append(str(it[1]))
    return out


def flatten_triggers(block: Any, neg: bool = False, in_or: bool = False) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    if not isinstance(block, list):
        return results
    for it in block:
        if it[0] != 'kv':
            continue
        k, op, v = it[1], it[2], it[3]
        if k in ('factor', 'add', 'mult', 'weight', 'fail_text', 'success_text', 'text'):
            continue
        if k in ('NOT', 'NOR'):
            results.extend(flatten_triggers(v, neg=not neg, in_or=(k == 'NOR' or in_or)))
        elif k == 'OR':
            results.extend(flatten_triggers(v, neg=neg, in_or=True))
        elif k in ('AND', 'custom_tooltip', 'limit', 'if', 'else_if', 'else', 'any_owned_pop_group', 'any_owned_planet', 'any_owned_leader', 'any_country', 'owner'):
            results.extend(flatten_triggers(v, neg=neg, in_or=in_or))
        elif isinstance(v, list):
            inner_vals = [f"{sub[1]}={sub[3]}" for sub in v if sub[0] == 'kv' and isinstance(sub[3], str)]
            results.append({'key': k, 'op': op, 'val': ','.join(inner_vals) or '{...}', 'neg': neg, 'or': in_or})
        else:
            results.append({'key': k, 'op': op, 'val': str(v), 'neg': neg, 'or': in_or})
    return results


def load_scripted_triggers(root: Path) -> dict[str, list[Any]]:
    triggers: dict[str, list[Any]] = {}
    st_dir = root / 'common' / 'scripted_triggers'
    if not st_dir.exists():
        return triggers
    for txt in sorted(st_dir.glob('*.txt')):
        for it in parse_file(txt):
            if it[0] == 'kv' and isinstance(it[3], list) and not it[1].startswith('@'):
                triggers[it[1]] = it[3]
    return triggers


class InlineScriptLoader:
    """Loads and caches Paradox common/inline_scripts files with $PARAM$ substitution."""

    def __init__(self, root: Path) -> None:
        self.base_dir = root / 'common' / 'inline_scripts'
        self._raw_cache: dict[str, str | None] = {}

    def resolve(self, val: Any) -> list[Any]:
        if not self.base_dir.exists():
            return []
        script_name: str | None = None
        params: dict[str, str] = {}
        if isinstance(val, str):
            script_name = val.strip().strip('"')
        elif isinstance(val, list):
            for it in val:
                if it[0] == 'kv' and isinstance(it[3], str):
                    if it[1] == 'script':
                        script_name = it[3].strip().strip('"')
                    else:
                        params[it[1]] = it[3]
        if not script_name:
            return []
        rel = script_name.replace('\\', '/').lstrip('/')
        if not rel.endswith('.txt'):
            rel += '.txt'
        if rel not in self._raw_cache:
            target = self.base_dir / rel
            if target.is_file():
                self._raw_cache[rel] = target.read_text(encoding='utf-8-sig', errors='replace')
            else:
                self._raw_cache[rel] = None
        raw = self._raw_cache[rel]
        if not raw:
            return []
        if params:
            for pk, pv in params.items():
                raw = raw.replace(f'${pk}$', pv)
        tokens = tokenize(raw)
        items, _ = parse_block(tokens, 0)
        return items


def _eval_and_3val(
    items: Any,
    var_name: str,
    var_val: bool,
    scripted_triggers: dict[str, list[Any]],
    inline_loader: InlineScriptLoader | None,
    depth: int = 0,
) -> bool | None:
    if not isinstance(items, list) or depth > 10:
        return None
    has_unknown = False
    for it in items:
        if it[0] != 'kv':
            continue
        k, op, v = it[1], it[2], it[3]
        if k in ('factor', 'add', 'mult', 'weight', 'fail_text', 'success_text', 'text'):
            continue
        if k == 'always' and isinstance(v, str):
            if v.lower() == 'no':
                return False
            continue
        r = _eval_item_3val(k, op, v, var_name, var_val, scripted_triggers, inline_loader, depth)
        if r is False:
            return False
        if r is None:
            has_unknown = True
    return None if has_unknown else True


def _eval_or_3val(
    items: Any,
    var_name: str,
    var_val: bool,
    scripted_triggers: dict[str, list[Any]],
    inline_loader: InlineScriptLoader | None,
    depth: int = 0,
) -> bool | None:
    if not isinstance(items, list) or depth > 10:
        return None
    has_unknown = False
    for it in items:
        if it[0] != 'kv':
            continue
        k, op, v = it[1], it[2], it[3]
        if k in ('factor', 'add', 'mult', 'weight', 'fail_text', 'success_text', 'text'):
            continue
        if k == 'always' and isinstance(v, str):
            if v.lower() == 'yes':
                return True
            continue
        r = _eval_item_3val(k, op, v, var_name, var_val, scripted_triggers, inline_loader, depth)
        if r is True:
            return True
        if r is None:
            has_unknown = True
    return None if has_unknown else False


def _eval_item_3val(
    k: str,
    op: str,
    v: Any,
    var_name: str,
    var_val: bool,
    scripted_triggers: dict[str, list[Any]],
    inline_loader: InlineScriptLoader | None,
    depth: int = 0,
) -> bool | None:
    if depth > 10:
        return None
    if k == var_name and isinstance(v, str):
        lv = v.lower()
        if lv in ('yes', 'no'):
            want = (lv == 'yes')
            return (var_val == want) if op in ('=', '==') else (var_val != want)
        return None
    if k == 'AND':
        return _eval_and_3val(v, var_name, var_val, scripted_triggers, inline_loader, depth + 1)
    if k == 'OR':
        return _eval_or_3val(v, var_name, var_val, scripted_triggers, inline_loader, depth + 1)
    if k in ('NOT', 'NOR'):
        # In Clausewitz script, NOT = { a b } is equivalent to NOR (neither a nor b)
        r = _eval_or_3val(v, var_name, var_val, scripted_triggers, inline_loader, depth + 1)
        return (not r) if r is not None else None
    if k == 'NAND':
        r = _eval_and_3val(v, var_name, var_val, scripted_triggers, inline_loader, depth + 1)
        return (not r) if r is not None else None
    if k in ('custom_tooltip', 'hidden_trigger'):
        return _eval_and_3val(v, var_name, var_val, scripted_triggers, inline_loader, depth + 1)
    if k == 'inline_script' and inline_loader is not None:
        expanded = inline_loader.resolve(v)
        if expanded:
            return _eval_and_3val(expanded, var_name, var_val, scripted_triggers, inline_loader, depth + 1)
        return None
    # Expand scripted_triggers automatically (zero hardcoding)
    if k in scripted_triggers and isinstance(v, str) and v.lower() in ('yes', 'no'):
        want = (v.lower() == 'yes')
        if op == '!=':
            want = not want
        r = _eval_and_3val(scripted_triggers[k], var_name, var_val, scripted_triggers, inline_loader, depth + 1)
        if r is None:
            return None
        return r if want else (not r)
    return None


def _collect_weight_modifiers(
    wm_block: Any,
    inline_loader: InlineScriptLoader | None,
    depth: int = 0,
) -> list[list[Any]]:
    mods: list[list[Any]] = []
    if not isinstance(wm_block, list) or depth > 6:
        return mods
    for it in wm_block:
        if it[0] != 'kv':
            continue
        if it[1] == 'modifier' and isinstance(it[3], list):
            mods.append(it[3])
        elif it[1] == 'inline_script' and inline_loader is not None:
            expanded = inline_loader.resolve(it[3])
            if expanded:
                mods.extend(_collect_weight_modifiers(expanded, inline_loader, depth + 1))
    return mods


def infer_binary_mode_from_ast(
    block: list[Any],
    var_name: str,
    true_label: str,
    false_label: str,
    local_vars: dict[str, float],
    scripted_triggers: dict[str, list[Any]],
    inline_loader: InlineScriptLoader | None,
) -> str:
    """
    Pure AST 3-valued partial evaluation to determine whether a tech or ascension perk
    is exclusively locked to `true_label`, `false_label`, or available to `'both'`.
    Checks:
      1. `potential` and `possible` (if definitely False when var=True -> disallow True, etc.)
      2. `weight_modifier` blocks with `factor = 0` (including inline_scripts):
         if the modifier condition is definitely True when var=True -> factor=0 always fires -> disallow True.
         Conditional factor=0 blocks (e.g. is_nomadic=no AND num_cosmic_storms<3) evaluate to Unknown and do NOT falsely exclude.
    """
    allow_true = True
    allow_false = True

    for sec in ('potential', 'possible'):
        sb = get_first(block, sec)
        if isinstance(sb, list):
            if _eval_and_3val(sb, var_name, True, scripted_triggers, inline_loader) is False:
                allow_true = False
            if _eval_and_3val(sb, var_name, False, scripted_triggers, inline_loader) is False:
                allow_false = False

    wm_block = get_first(block, 'weight_modifier')
    if isinstance(wm_block, list):
        for mod in _collect_weight_modifiers(wm_block, inline_loader):
            f_val = resolve_num(get_first(mod, 'factor'), local_vars)
            if f_val == 0:
                if _eval_and_3val(mod, var_name, True, scripted_triggers, inline_loader) is True:
                    allow_true = False
                if _eval_and_3val(mod, var_name, False, scripted_triggers, inline_loader) is True:
                    allow_false = False

    if allow_true and not allow_false:
        return true_label
    if allow_false and not allow_true:
        return false_label
    return 'both'


def propagate_exclusive_modes(all_nodes: list[dict[str, Any]]) -> dict[str, int]:
    """
    Fixed-point transitive propagation of `nomad_mode` and `ship_mode` across prerequisite chains:
      - If any required prerequisite (`prereq_and` or AP `potential` hard-unlock) has mode != 'both', inherit it.
      - If all members of any `prereq_or_groups` entry exist and share the same mode != 'both', inherit it.
    """
    node_map = {n['id']: n for n in all_nodes}
    stats = {'nomad_propagated': 0, 'ship_propagated': 0}

    for field, stat_key in (('nomad_mode', 'nomad_propagated'), ('ship_mode', 'ship_propagated')):
        changed = True
        while changed:
            changed = False
            for n in all_nodes:
                if n.get(field, 'both') != 'both':
                    continue
                inherited: set[str] = set()
                req_parents = list(n.get('prereq_and', []))
                for link in n.get('ap_links', []):
                    if link.get('raw_factor') == 'potential' and link.get('ap_id'):
                        req_parents.append(link['ap_id'])
                for pid in req_parents:
                    p = node_map.get(pid)
                    if p and p.get(field, 'both') != 'both':
                        inherited.add(p[field])
                for grp in n.get('prereq_or_groups', []):
                    if not grp:
                        continue
                    resolved = [node_map.get(pid) for pid in grp]
                    if all(p is not None for p in resolved):
                        modes = {p.get(field, 'both') for p in resolved if p is not None}
                        if len(modes) == 1:
                            m = next(iter(modes))
                            if m != 'both':
                                inherited.add(m)
                if len(inherited) == 1:
                    n[field] = next(iter(inherited))
                    stats[stat_key] += 1
                    changed = True
    return stats


LOC_LINE_RE = re.compile(r'^\s*([A-Za-z0-9_.\-]+):\d*\s+"((?:\\.|[^"\\])*)"')
COLOR_STRIP_RE = re.compile(r'§[A-Za-z0-9!]|\[\'[^\']+\'\]')


def load_localisation(loc_dir: Path, lang: str = 'zh', variables: dict[str, float] | None = None) -> dict[str, str]:
    loc: dict[str, str] = {}
    if not loc_dir.exists():
        return loc
    for yml in sorted(loc_dir.rglob('*.yml')):
        for line in yml.read_text(encoding='utf-8-sig', errors='replace').splitlines():
            m = LOC_LINE_RE.match(line)
            if m:
                key, val = m.group(1), m.group(2)
                val = val.replace('\\n', ' ').replace('\\"', '"')
                val = COLOR_STRIP_RE.sub('', val).strip()
                if key not in loc:
                    loc[key] = val
    loc_lower = {k.lower(): v for k, v in loc.items() if v}
    ref_re = re.compile(r'\$([A-Za-z0-9_.\-]+)(?:\|[^$]+)?\$')
    for _ in range(4):
        for k, v in list(loc.items()):
            if '$' in v:
                def _sub(m):
                    rk = m.group(1)
                    if rk.startswith('i_'):
                        return ''
                    return loc.get(rk) or loc_lower.get(rk.lower()) or m.group(0)
                nv = ref_re.sub(_sub, v)
                if nv != v:
                    loc[k] = nv
                    if nv:
                        loc_lower[k.lower()] = nv
    # Resolve £resource£ inline icons into localized resource names (avoiding duplicates)
    icon_alias = {
        'physics': 'physics_research',
        'society': 'society_research',
        'engineering': 'engineering_research',
        'trade_value': 'trade',
        'pop': 'POP',
        'job': 'JOB',
        'unity': 'unity',
        'energy': 'energy',
        'minerals': 'minerals',
        'food': 'food',
        'alloys': 'alloys',
        'consumer_goods': 'consumer_goods',
        'minor_artifacts': 'minor_artifacts',
        'exotic_gases': 'exotic_gases',
        'rare_crystals': 'rare_crystals',
        'volatile_motes': 'volatile_motes',
        'sr_dark_matter': 'sr_dark_matter',
        'sr_zro': 'sr_zro',
        'sr_living_metal': 'sr_living_metal',
        'nanites': 'nanites',
        'astral_threads': 'astral_threads',
        'amenities': 'amenities',
        'housing': 'housing',
    }
    icon_tok_re = re.compile(r'£([A-Za-z0-9_]+)£')
    script_var_re = re.compile(r'\$(@[A-Za-z0-9_]+)(?:\|([^$]+))?\$')
    clean_placeholder_re = re.compile(r'\$(?:POINTS|VAL|VALUE|NUM)[^$]*\$')
    placeholder_word = 'value' if lang == 'en' else '数值'

    def _fmt_script_var(m: re.Match[str]) -> str:
        if not variables:
            return m.group(0)
        vname = m.group(1)
        fmt = m.group(2) or ''
        val = variables.get(vname)
        if val is None:
            return m.group(0)
        if '%' in fmt:
            pct = val * 100.0
            sign = '+' if ('+' in fmt and pct >= 0) else ''
            s = f'{pct:.1f}'.rstrip('0').rstrip('.')
            return f'{sign}{s}%'
        s = f'{val:.2f}'.rstrip('0').rstrip('.')
        sign = '+' if ('+' in fmt and val >= 0) else ''
        return f'{sign}{s}'

    for k, v in list(loc.items()):
        nv = v
        if '£' in nv:
            def _sub_icon(m: re.Match[str]) -> str:
                raw_ic = m.group(1).lower()
                alias = icon_alias.get(raw_ic, raw_ic)
                lbl = loc.get(alias) or loc_lower.get(alias.lower()) or ''
                if lbl and '£' not in lbl and '$' not in lbl and len(lbl) <= 20:
                    # Avoid duplicating if the label is already adjacent to the icon
                    start, end = m.span()
                    ctx = nv[max(0, start - len(lbl) - 2):min(len(nv), end + len(lbl) + 2)]
                    if lbl in ctx:
                        return ''
                    return lbl
                return ''
            nv = icon_tok_re.sub(_sub_icon, nv)
        if '$' in nv:
            if variables and '$@' in nv:
                nv = script_var_re.sub(_fmt_script_var, nv)
            nv = nv.replace('$t$', '')
            nv = clean_placeholder_re.sub(placeholder_word, nv)
        if '[' in nv:
            nv = clean_dynamic_placeholders(nv, lang=lang)
        if nv != v:
            loc[k] = re.sub(r'\s{2,}', ' ', nv).strip()
    return loc


_JOB_MACRO_MAP_ZH = {
    'miner': '矿工', 'technician': '技工', 'farmer': '农夫', 'researcher': '研究员',
    'metallurgist': '冶金师', 'artisan': '工匠', 'bureaucrat': '行政官', 'priest': '祭司',
    'trader': '商人', 'clerk': '职员', 'soldier': '士兵', 'enforcer': '执法者',
    'entertainer': '演艺人员', 'politician': '政客', 'chemist': '化工业者',
    'translucer': '水晶提炼师', 'gasrefiner': '气体精炼师', 'cultureworker': '文化工作者',
    'healthcare': '医疗工作者', 'angler': '渔夫', 'pearl': '采珠人', 'scrap': '拾荒者',
    'foundry': '冶金师', 'factory': '工匠', 'physicist': '物理学家', 'biologist': '生物学家',
    'engineer': '工程师', 'coordinator': '协调者', 'synapse': '突触无人机',
    'maintenance': '维护无人机', 'evaluator': '评估无人机', 'replicator': '组装无人机',
    'spawning_drone': '繁殖无人机', 'roboticist': '机器人学家', 'necromancer': '死灵法师',
    'telepath': '灵能者',
}
_JOB_MACRO_MAP_EN = {
    'miner': 'Miner', 'technician': 'Technician', 'farmer': 'Farmer', 'researcher': 'Researcher',
    'metallurgist': 'Metallurgist', 'artisan': 'Artisan', 'bureaucrat': 'Bureaucrat', 'priest': 'Priest',
    'trader': 'Trader', 'clerk': 'Clerk', 'soldier': 'Soldier', 'enforcer': 'Enforcer',
    'entertainer': 'Entertainer', 'politician': 'Politician', 'chemist': 'Chemist',
    'translucer': 'Translucer', 'gasrefiner': 'Gas Refiner', 'cultureworker': 'Culture Worker',
    'healthcare': 'Medical Worker', 'angler': 'Angler', 'pearl': 'Pearl Diver', 'scrap': 'Scrap Miner',
    'foundry': 'Metallurgist', 'factory': 'Artisan', 'physicist': 'Physicist', 'biologist': 'Biologist',
    'engineer': 'Engineer', 'coordinator': 'Coordinator', 'synapse': 'Synapse Drone',
    'maintenance': 'Maintenance Drone', 'evaluator': 'Evaluator', 'replicator': 'Replicator',
    'spawning_drone': 'Spawning Drone', 'roboticist': 'Roboticist', 'necromancer': 'Necromancer',
    'telepath': 'Telepath',
}
_DYNAMIC_BRACKET_RE = re.compile(r'\[([A-Za-z0-9_.:| ]+)\]')


def clean_dynamic_placeholders(text: str, lang: str = 'zh') -> str:
    """Gracefully replace Paradox runtime [...] script-evaluation brackets for static display."""
    if '[' not in text:
        return text
    is_en = (lang == 'en')
    job_macro_map = _JOB_MACRO_MAP_EN if is_en else _JOB_MACRO_MAP_ZH

    def _replace_bracket(m: re.Match[str]) -> str:
        inner = m.group(1).strip()
        if not inner:
            return ''
        low = inner.lower()
        # 1. Job swap / job plural macros
        for prefix, lbl in job_macro_map.items():
            if prefix in low:
                return lbl
        # 2. Ideology / Ethic runtime macros (e.g. [owner.ideology.GetEthicNoun], [owner.ideology.GetName])
        if any(tok in low for tok in ('ideolog', 'ethicnoun', 'ethiclower', 'getethic', 'fowideal', 'fowchain')):
            if 'adj' in low and is_en:
                return 'Ideological'
            return 'Ideology' if is_en else '意识形态'
        # 3. Planet / Capital / Colony scopes
        if any(tok in low for tok in ('planet', 'capital', 'colony')):
            return 'Planet' if is_en else '星球'
        # 4. System / Star scopes
        if any(tok in low for tok in ('solar_system', 'system', 'starname')):
            return 'System' if is_en else '星系'
        # 5. Species scopes
        if 'species' in low:
            return 'Species' if is_en else '物种'
        # 6. Leader / Ruler / Scientist / Custodian / Advocate scopes
        if any(tok in low for tok in ('leader', 'ruler', 'scientist', 'admiral', 'general', 'governor', 'advocate', 'custodian')):
            return 'Leader' if is_en else '领袖'
        # 7. Precursor / Faction / Federation scopes
        if 'precursor' in low:
            return 'Precursor' if is_en else '先驱者'
        if 'faction' in low:
            return 'Faction' if is_en else '派系'
        if 'federation' in low:
            return 'Federation' if is_en else '联邦'
        # 8. Owner / Root / Country / Empire GetName / GetAdj macros
        if any(tok in low for tok in ('owner', 'root', 'country', 'empire', 'from', 'this', 'prev')) and any(
            g in low for g in ('getname', 'getadj', 'getplural')
        ):
            return 'Empire' if is_en else '帝国'
        return ''

    cleaned = _DYNAMIC_BRACKET_RE.sub(_replace_bracket, text)
    cleaned = re.sub(r' {2,}', ' ', cleaned)
    return cleaned.strip()


_GLOBAL_VARS_CACHE: dict[str, dict[str, float]] = {}


def load_variables(root: Path) -> dict[str, float]:
    variables: dict[str, float] = {}
    raw_entries: list[tuple[str, str]] = []
    var_dir = root / 'common' / 'scripted_variables'
    if not var_dir.exists():
        return variables
    for txt in sorted(var_dir.glob('*.txt')):
        for it in parse_file(txt):
            if it[0] == 'kv' and it[1].startswith('@') and isinstance(it[3], str):
                val = resolve_num(it[3], variables)
                if val is not None:
                    variables[it[1]] = val
                else:
                    raw_entries.append((it[1], it[3]))
    # Multi-pass resolution for chained @var = @other_var definitions across files
    for _ in range(4):
        if not raw_entries:
            break
        remaining: list[tuple[str, str]] = []
        progressed = False
        for k, rv in raw_entries:
            val = resolve_num(rv, variables)
            if val is not None:
                variables[k] = val
                progressed = True
            else:
                remaining.append((k, rv))
        raw_entries = remaining
        if not progressed:
            break
    _GLOBAL_VARS_CACHE[str(root.resolve())] = dict(variables)
    return variables


def _get_global_variables(root: Path | None) -> dict[str, float]:
    if root is None:
        return {}
    key = str(root.resolve())
    cached = _GLOBAL_VARS_CACHE.get(key)
    if cached is not None:
        return cached
    return load_variables(root)


SPRITE_BLOCK_RE = re.compile(r'spriteType\s*=\s*\{([^{}]*(?:\{[^{}]*\}[^{}]*)*)\}', re.IGNORECASE)
SPRITE_NAME_RE = re.compile(r'\bname\s*=\s*"([^"]+)"', re.IGNORECASE)
SPRITE_TEX_RE = re.compile(r'\btexturefile\s*=\s*"([^"]+)"', re.IGNORECASE)
ICONS_PREFIX_RE = re.compile(r'^(?:\.?/)?gfx/interface/icons/', re.IGNORECASE)
IMG_EXT_RE = re.compile(r'\.(?:dds|tga|png|bmp|webp)$', re.IGNORECASE)
MEGA_STAGE_RE = re.compile(r'_(?:\d+|site|restored|ruined|permanently_ruined|abandoned)$', re.IGNORECASE)


class IconResolver:
    """Auto-indexes data/stellaris/icons/**/*.webp and data/stellaris/interface_gfx/**/*.gfx."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.icons_dir = root / 'icons'
        self.gfx_dir = root / 'interface_gfx'
        self.by_rel_lower: dict[str, str] = {}
        self.by_subdir: dict[str, dict[str, str]] = {}
        self.by_stem_global: dict[str, str] = {}
        self.gfx_map: dict[str, str] = {}
        self.total_icons = 0
        self.total_gfx_sprites = 0
        self._scan_icons()
        self._parse_gfx()

    def _scan_icons(self) -> None:
        if not self.icons_dir.exists():
            return
        candidates: list[tuple[int, int, str, str, str]] = []
        for p in self.icons_dir.rglob('*.webp'):
            if not p.is_file():
                continue
            rel = p.relative_to(self.icons_dir).as_posix()
            parts = rel.split('/')
            top_sub = parts[0].lower() if len(parts) > 1 else ''
            stem_lower = p.stem.lower()
            is_legacy = 1 if any(seg.lower() in ('unused', 'old_production', 'tech_templates') for seg in parts[:-1]) else 0
            candidates.append((is_legacy, len(parts), rel, top_sub, stem_lower))

        candidates.sort(key=lambda x: (x[0], x[1], x[2]))
        self.total_icons = len(candidates)
        for _, _, rel, top_sub, stem_lower in candidates:
            self.by_rel_lower.setdefault(rel.lower(), rel)
            if top_sub:
                self.by_subdir.setdefault(top_sub, {}).setdefault(stem_lower, rel)
            self.by_stem_global.setdefault(stem_lower, rel)

    def _match_texturefile(self, texturefile: str) -> str:
        norm = texturefile.strip().replace('\\', '/').lstrip('/')
        has_icons_prefix = bool(ICONS_PREFIX_RE.match(norm))
        rel = ICONS_PREFIX_RE.sub('', norm)
        rel_webp = IMG_EXT_RE.sub('.webp', rel)
        if not rel_webp.lower().endswith('.webp'):
            rel_webp += '.webp'

        exact = self.by_rel_lower.get(rel_webp.lower())
        if exact:
            return exact

        parts = rel_webp.split('/')
        stem_lower = Path(rel_webp).stem.lower()
        if len(parts) > 1:
            sub_hit = self.by_subdir.get(parts[0].lower(), {}).get(stem_lower)
            if sub_hit:
                return sub_hit

        if has_icons_prefix:
            return self.by_stem_global.get(stem_lower, '')
        return ''

    def _parse_gfx(self) -> None:
        if not self.gfx_dir.exists():
            return
        for gfx_path in sorted(self.gfx_dir.rglob('*.gfx')):
            if not gfx_path.is_file():
                continue
            text = gfx_path.read_text(encoding='utf-8-sig', errors='replace')
            for m in SPRITE_BLOCK_RE.finditer(text):
                body = m.group(1)
                nm = SPRITE_NAME_RE.search(body)
                tf = SPRITE_TEX_RE.search(body)
                if not nm or not tf:
                    continue
                self.total_gfx_sprites += 1
                sprite_name = nm.group(1).strip().lower()
                matched = self._match_texturefile(tf.group(1))
                if matched and sprite_name not in self.gfx_map:
                    self.gfx_map[sprite_name] = matched

    def _try_ref(self, ref: str | None, preferred_subdirs: tuple[str, ...]) -> str:
        if not ref or not isinstance(ref, str):
            return ''
        cleaned = ref.strip().replace('\\', '/')
        if not cleaned:
            return ''
        cl = cleaned.lower()

        # 1. Exact GFX_ sprite lookup
        if cl in self.gfx_map:
            return self.gfx_map[cl]

        # 2. Direct relative path match (if ref contains '/' or '.webp'/'.dds')
        rel = ICONS_PREFIX_RE.sub('', cl.lstrip('/'))
        rel_webp = IMG_EXT_RE.sub('.webp', rel)
        if not rel_webp.endswith('.webp'):
            rel_webp += '.webp'
        if rel_webp in self.by_rel_lower:
            return self.by_rel_lower[rel_webp]

        # 3. Stem match within preferred subdirectories (also strip leading gfx_ prefix)
        stem = Path(rel_webp).stem.lower()
        stem_candidates = (stem, stem[4:]) if stem.startswith('gfx_') and len(stem) > 4 else (stem,)
        for st in stem_candidates:
            for sub in preferred_subdirs:
                hit = self.by_subdir.get(sub.lower(), {}).get(st)
                if hit:
                    return hit

        # 4. GFX_ prefixed sprite lookup (e.g. GFX_<id>)
        if not cl.startswith('gfx_'):
            gfx_hit = self.gfx_map.get(f'gfx_{stem}')
            if gfx_hit:
                return gfx_hit

        # 5. Safe global stem fallback for explicitly prefixed Paradox icon keys
        safe_prefixes = (
            'gfx_', 'spaceport_module_', 'spaceport_', 'starbase_', 'sb_', 'sm_',
            'building_', 'district_', 'decision_', 'ship_part_', 'megastructure_',
            'edict_', 'resolution_', 'trait_',
        )
        if cl.startswith(safe_prefixes):
            for st in stem_candidates:
                ghit = self.by_stem_global.get(st)
                if ghit:
                    return ghit

        return ''

    def resolve(
        self,
        raw_icon: Any,
        entity_id: str,
        preferred_subdirs: tuple[str, ...],
        extra_candidates: tuple[str, ...] = (),
    ) -> str:
        if isinstance(raw_icon, str) and raw_icon.strip():
            hit = self._try_ref(raw_icon, preferred_subdirs)
            if hit:
                return hit
        hit = self._try_ref(entity_id, preferred_subdirs)
        if hit:
            return hit
        for cand in extra_candidates:
            if cand:
                hit = self._try_ref(cand, preferred_subdirs)
                if hit:
                    return hit
        return ''

    def resolve_tech(self, tech_id: str, raw_icon: Any = None) -> str:
        return self.resolve(
            raw_icon,
            tech_id,
            ('technologies',),
            extra_candidates=(f'GFX_technology_{tech_id}',),
        )

    def resolve_ascension_perk(self, ap_id: str, raw_icon: Any = None) -> str:
        return self.resolve(
            raw_icon,
            ap_id,
            ('ascension_perks',),
        )

    def resolve_building(self, bld_id: str, raw_icon: Any = None) -> str:
        extras: list[str] = [f'GFX_{bld_id}']
        if not bld_id.lower().startswith('building_'):
            extras.append(f'building_{bld_id}')
            extras.append(f'GFX_building_{bld_id}')
        tier_stripped = re.sub(r'_[1-5]$', '', bld_id)
        if tier_stripped and tier_stripped != bld_id:
            extras.extend([tier_stripped, f'{tier_stripped}_1'])
        return self.resolve(
            raw_icon,
            bld_id,
            ('buildings', 'modules'),
            extra_candidates=tuple(extras),
        )

    @staticmethod
    def _component_base_variants(name: str) -> list[str]:
        """Generate normalized component key variants by stripping slot/size and BIO_ prefixes/infixes."""
        if not name or not isinstance(name, str):
            return []
        out: list[str] = []
        seen: set[str] = set()

        def _add(v: str) -> None:
            v = v.strip('_')
            vl = v.lower()
            if v and vl not in seen:
                seen.add(vl)
                out.append(v)

        _add(name)
        size_re = re.compile(
            r'^(?:EXTRA_LARGE|POINT_DEFENCE|CORVETTE|DESTROYER|CRUISER|BATTLESHIP|'
            r'STARBASE|JUGGERNAUT|COLOSSUS|BIOSHIP|STINGER|MAULER|WEAVER|HARBINGER|'
            r'SMALL|MEDIUM|LARGE|TITAN|TORPEDO|PD)_',
            re.IGNORECASE,
        )
        cur = name
        for _ in range(3):
            nxt = size_re.sub('', cur)
            if nxt == cur:
                break
            _add(nxt)
            cur = nxt

        # Strip BIO_ prefix and _BIO_ infix on all collected forms
        for base in list(out):
            no_bio_prefix = re.sub(r'^BIO_', '', base, flags=re.IGNORECASE)
            if no_bio_prefix != base:
                _add(no_bio_prefix)
            no_bio_infix = re.sub(r'_BIO_', '_', base, flags=re.IGNORECASE)
            if no_bio_infix != base:
                _add(no_bio_infix)
            no_bio_both = re.sub(r'^BIO_', '', no_bio_infix, flags=re.IGNORECASE)
            if no_bio_both != base:
                _add(no_bio_both)
        return out

    @staticmethod
    def _starbase_base_variants(name: str) -> list[str]:
        """Generate normalized starbase building/module stems by stripping waystation/orbital_ring/GFX prefixes."""
        if not name or not isinstance(name, str):
            return []
        out: list[str] = []
        seen: set[str] = set()

        def _add(v: str) -> None:
            v = v.strip('_').strip()
            vl = v.lower()
            if v and vl not in seen:
                seen.add(vl)
                out.append(v)

        _add(name)
        prefix_re = re.compile(
            r'^(?:gfx_|spaceport_module_|spaceport_|starbase_|waystation_|orbital_ring_|orbitalring_|arkship_|sb_|sm_)',
            re.IGNORECASE,
        )
        cur = name
        for _ in range(4):
            nxt = prefix_re.sub('', cur)
            if nxt == cur or not nxt:
                break
            _add(nxt)
            cur = nxt
        return out

    def resolve_unlockable(
        self,
        sub: str,
        eid: str,
        raw_icon: Any = None,
        component_set: Any = None,
        component_set_icon: Any = None,
    ) -> str:
        subdir_map: dict[str, tuple[str, ...]] = {
            'buildings': ('buildings', 'modules'),
            'districts': ('districts', 'zones', 'buildings'),
            'component_templates': ('ship_parts', 'mutations'),
            'starbase_buildings': ('modules', 'buildings', 'ship_parts', 'megastructures', 'megastructure_modules'),
            'starbase_modules': ('modules', 'buildings', 'ship_parts', 'megastructures', 'megastructure_modules'),
            'megastructures': ('megastructures', 'megastructure_modules', 'buildings'),
            'decisions': ('decisions', 'edicts', 'buildings', 'districts', 'planet_modifiers'),
            'resolutions': ('resolutions', 'diplomacy', 'decisions', 'edicts'),
            'ship_sizes': ('ship_parts', 'ship_categories', 'modules'),
            'deposits': ('deposits', 'buildings', 'districts'),
            'armies': ('armies', 'army_attachments', 'ship_parts', 'jobs'),
            'edicts': ('edicts', 'decisions', 'modifiers', 'technologies'),
            'traits': ('traits',),
        }
        preferred = subdir_map.get(sub, (sub,))
        extras: list[str] = []
        if sub == 'component_templates':
            if isinstance(component_set_icon, str) and component_set_icon.strip():
                extras.append(component_set_icon.strip())
            if isinstance(component_set, str) and component_set:
                extras.append(component_set)
                if not component_set.lower().startswith('ship_part_'):
                    extras.append(f'ship_part_{component_set}')
            if not eid.lower().startswith('ship_part_'):
                extras.append(f'ship_part_{eid}')
            # Stripped size-prefix & BIO_ prefix/infix variants (e.g. BIO_ENERGY_LANCE_2 -> ship_part_energy_lance_2)
            for seed in (eid, component_set if isinstance(component_set, str) else ''):
                for var in self._component_base_variants(seed):
                    extras.append(var)
                    if not var.lower().startswith('ship_part_'):
                        extras.append(f'ship_part_{var}')
                        extras.append(f'GFX_ship_part_{var}')
            # If raw_icon is GFX_mutation_*, also try its stripped stem in mutations/ship_parts
            for ic in (raw_icon, component_set_icon):
                if isinstance(ic, str) and ic.lower().startswith('gfx_mutation_'):
                    mstem = ic[len('GFX_mutation_'):]
                    if mstem:
                        extras.extend([mstem, f'ship_part_{mstem}', f'ship_part_bio_{mstem}'])
        elif sub == 'megastructures':
            base = MEGA_STAGE_RE.sub('', eid)
            for b in (eid, base):
                if b:
                    extras.extend([b, f'GFX_{b}', f'GFX_megastructure_{b}', f'megastructure_{b}'])
        elif sub in ('starbase_buildings', 'starbase_modules'):
            seeds = [eid]
            if isinstance(raw_icon, str) and raw_icon.strip():
                seeds.insert(0, raw_icon.strip())
            seen_b: set[str] = set()
            for seed in seeds:
                for b in self._starbase_base_variants(seed):
                    bl = b.lower()
                    if bl in seen_b:
                        continue
                    seen_b.add(bl)
                    extras.extend([
                        f'GFX_starbase_{b}',
                        f'GFX_spaceport_module_{b}',
                        f'GFX_spaceport_{b}',
                        f'spaceport_module_{b}',
                        f'spaceport_{b}',
                        f'sb_{b}',
                        f'sm_{b}',
                        f'starbase_{b}',
                        f'building_{b}',
                        f'ship_part_{b}',
                        b,
                    ])
        elif sub == 'decisions':
            extras.append(f'GFX_{eid}')
            if not eid.lower().startswith('decision_'):
                extras.extend([f'decision_{eid}', f'GFX_decision_{eid}'])
            else:
                stripped = eid[len('decision_'):]
                if stripped:
                    extras.extend([stripped, f'GFX_decision_{stripped}'])
        elif sub == 'resolutions':
            extras.append(f'GFX_{eid}')
            if not eid.lower().startswith('resolution_'):
                extras.extend([f'resolution_{eid}', f'GFX_resolution_{eid}'])
            else:
                stripped = eid[len('resolution_'):]
                if stripped:
                    extras.extend([stripped, f'GFX_resolution_{stripped}'])
        elif sub == 'edicts':
            extras.extend([f'GFX_{eid}', f'GFX_edict_{eid}', f'edict_{eid}'])
            if eid.lower().startswith('edict_'):
                extras.append(eid[len('edict_'):])
        elif sub == 'districts':
            extras.append(f'GFX_{eid}')
            if not eid.lower().startswith('district_'):
                extras.extend([f'district_{eid}', f'GFX_district_{eid}'])
            else:
                extras.append(eid[len('district_'):])
        elif sub == 'deposits':
            extras.append(f'GFX_{eid}')
            if eid.lower().startswith('d_'):
                extras.append(eid[2:])
        elif sub == 'traits':
            extras.append(f'GFX_{eid}')
            if eid.lower().startswith('trait_'):
                extras.append(eid[len('trait_'):])

        hit = self.resolve(raw_icon, eid, preferred, extra_candidates=tuple(extras))
        if hit:
            return hit

        # Final fallback for bio/tech-specific components whose icon exists under technologies/ (e.g. tech_bio_plasma_1)
        if sub == 'component_templates':
            for seed in (component_set if isinstance(component_set, str) else '', eid):
                for var in self._component_base_variants(seed):
                    tech_hit = self._try_ref(f'tech_{var.lower()}', ('technologies',))
                    if tech_hit:
                        return tech_hit
        return ''


MOD_GLOSS_WORDS = {
    'planet': '行星', 'pop': '人口', 'pops': '人口', 'jobs': '岗位', 'job': '岗位',
    'country': '帝国', 'empire': '帝国', 'ship': '舰船', 'ships': '舰船', 'fleet': '舰队',
    'starbase': '星基', 'army': '陆军', 'leader': '领袖', 'station': '空间站',
    'mining': '采矿', 'research': '科研', 'physics': '物理学', 'society': '社会学', 'engineering': '工程学',
    'energy': '能量币', 'minerals': '矿物', 'food': '食物', 'alloys': '合金', 'consumer_goods': '消费品',
    'unity': '凝聚力', 'trade': '贸易', 'hull': '船体值', 'armor': '装甲', 'shield': '护盾',
    'weapon': '武器', 'damage': '伤害', 'fire_rate': '射速', 'speed': '速度', 'evasion': '闪避',
    'produces': '产出', 'upkeep': '维护费', 'cost': '造价', 'build_speed': '建造速度',
    'capacity': '容量', 'limit': '上限', 'max': '上限', 'size': '规模', 'growth': '增长',
    'habitability': '宜居度', 'happiness': '幸福度', 'stability': '稳定度', 'amenities': '舒适度',
    'arkship': '方舟舰', 'nomadic': '游牧', 'bioship': '生物舰', 'megastructure': '巨构',
    'add': '', 'mult': '', 'base': '基础', 'bonus': '加成', 'category': '', 'resource': '资源',
    'resources': '资源', 'districts': '区划', 'buildings': '建筑', 'building': '建筑', 'slots': '槽位',
}

def humanize_mod_key(key: str, lang: str = 'zh') -> str:
    parts = [p for p in key.lower().split('_') if p]
    if lang == 'en':
        skip = {'add', 'mult', 'category'}
        words = [p.capitalize() for p in parts if p not in skip]
        dedup: list[str] = []
        for w in words:
            if not dedup or dedup[-1] != w:
                dedup.append(w)
        return ' '.join(dedup) if dedup else key
    mapped = []
    for p in parts:
        w = MOD_GLOSS_WORDS.get(p)
        if w is None:
            mapped.append(p)
        elif w:
            mapped.append(w)
    dedup = []
    for w in mapped:
        if not dedup or dedup[-1] != w:
            dedup.append(w)
    return ''.join(dedup) if dedup else key

MOD_SCOPE_PREFIXES = (
    'country', 'leader', 'planet', 'pop', 'ship', 'starbase',
    'army', 'species', 'fleet', 'megastructure', 'federation', 'district',
)
PERCENT_MODIFIER_SUFFIXES = ('_mult', '_chance', '_speed', '_exp_gain')


def build_loc_lower(loc: dict[str, str]) -> dict[str, str]:
    loc_lower: dict[str, str] = {}
    for k, v in loc.items():
        kl = k.lower()
        if kl not in loc_lower and v:
            loc_lower[kl] = v
    return loc_lower


def resolve_modifier_label(
    key: str,
    loc: dict[str, str],
    loc_lower: dict[str, str] | None = None,
    lang: str = 'zh',
) -> str:
    if loc_lower is None:
        loc_lower = build_loc_lower(loc)
    kl = key.lower()
    candidates = [f'mod_{kl}']
    for scope in MOD_SCOPE_PREFIXES:
        candidates.append(f'mod_{scope}_{kl}')
    candidates.append(kl)
    for suffix in ('_mult', '_add'):
        if kl.endswith(suffix) and len(kl) > len(suffix):
            base = kl[:-len(suffix)]
            candidates.append(f'mod_{base}')
            for scope in MOD_SCOPE_PREFIXES:
                candidates.append(f'mod_{scope}_{base}')
    for cand in candidates:
        val = loc_lower.get(cand)
        if val:
            return val
    return humanize_mod_key(key, lang=lang)


def format_modifier_effect(
    key: str,
    raw_val: Any,
    variables: dict[str, float],
    loc: dict[str, str],
    loc_lower: dict[str, str] | None = None,
    lang: str = 'zh',
) -> str | None:
    if key in ('description_parameters', 'show_only_custom_tooltip', 'hidden_effect'):
        return None
    if key in ('description', 'custom_tooltip') and isinstance(raw_val, str):
        if loc_lower is not None:
            return loc.get(raw_val) or loc_lower.get(raw_val.lower()) or raw_val
        return loc.get(raw_val, raw_val)
    if isinstance(raw_val, list):
        return None
    label = resolve_modifier_label(key, loc, loc_lower, lang=lang)
    num = resolve_num(raw_val, variables)
    if num is None:
        return f'{label}: {raw_val}'
    if key.lower().endswith(PERCENT_MODIFIER_SUFFIXES):
        pct = round(num * 100, 1)
        pct_str = f'{int(pct)}' if pct == int(pct) else f'{pct}'
        sign = '+' if pct > 0 else ''
        return f'{label} {sign}{pct_str}%'
    num_str = f'{int(num):,}' if num == int(num) else f'{num}'
    sign = '+' if num > 0 else ''
    return f'{label} {sign}{num_str}'


def extract_effects(
    block: list[Any],
    variables: dict[str, float],
    loc: dict[str, str],
    loc_lower: dict[str, str] | None = None,
    lang: str = 'zh',
) -> list[str]:
    if loc_lower is None:
        loc_lower = build_loc_lower(loc)
    effects: list[str] = []
    for mod_blk in get_all(block, 'modifier'):
        if not isinstance(mod_blk, list):
            continue
        for it in mod_blk:
            if it[0] == 'kv':
                eff = format_modifier_effect(it[1], it[3], variables, loc, loc_lower, lang=lang)
                if eff and eff not in effects:
                    effects.append(eff)
    for pf in get_all(block, 'prereqfor_desc'):
        if not isinstance(pf, list):
            continue
        for sub in pf:
            if sub[0] == 'kv' and isinstance(sub[3], list):
                title_k = get_first(sub[3], 'title')
                if isinstance(title_k, str):
                    txt = loc.get(title_k, title_k)
                    if txt and txt not in effects:
                        effects.append(txt)
    ff_prefix = 'Unlocks Feature: ' if lang == 'en' else '特性解锁: '
    for ff_blk in get_all(block, 'feature_flags'):
        for flag in get_bare_list(ff_blk):
            txt = loc.get(f'feature_{flag}') or loc.get(flag) or f'{ff_prefix}{flag}'
            if txt and txt not in effects:
                effects.append(txt)
    return effects


def extract_technologies(root: Path, variables: dict[str, float], loc: dict[str, str], loc_lower: dict[str, str] | None = None, icon_resolver: IconResolver | None = None, scripted_triggers: dict[str, list[Any]] | None = None, inline_loader: InlineScriptLoader | None = None, lang: str = 'zh') -> list[dict[str, Any]]:
    if loc_lower is None:
        loc_lower = build_loc_lower(loc)
    tech_dir = root / 'common' / 'technology'
    techs: list[dict[str, Any]] = []
    seen: set[str] = set()

    for txt in sorted(tech_dir.glob('*.txt')):
        if txt.name.startswith('000_') or 'repeatable' in txt.name:
            continue
        ast = parse_file(txt)
        local_vars = dict(variables)
        for it in ast:
            if it[0] == 'kv' and it[1].startswith('@') and isinstance(it[3], str):
                try:
                    local_vars[it[1]] = float(it[3])
                except ValueError:
                    pass

        for it in ast:
            if it[0] != 'kv' or not isinstance(it[3], list):
                continue
            tid = it[1]
            if tid.startswith('@') or tid in seen:
                continue
            block = it[3]
            area = get_first(block, 'area')
            if area not in ('physics', 'society', 'engineering'):
                continue
            seen.add(tid)

            tier_num = resolve_num(get_first(block, 'tier', '0'), local_vars)
            tier = max(0, min(5, int(tier_num))) if tier_num is not None else 0
            cost_num = resolve_num(get_first(block, 'cost'), local_vars)
            weight_num = resolve_num(get_first(block, 'weight'), local_vars)
            cats = get_bare_list(get_first(block, 'category'))
            cat_id = cats[0] if cats else ''
            prereq_and, prereq_or_groups = parse_prerequisites_block(get_first(block, 'prerequisites'))
            effects = extract_effects(block, local_vars, loc, loc_lower, lang=lang)

            pot_block = get_first(block, 'potential')
            pot_triggers = flatten_triggers(pot_block) if isinstance(pot_block, list) else []
            pot_ast = ast_to_expr(pot_block, 0, scripted_triggers, inline_loader) if isinstance(pot_block, list) else []

            wm_block = get_first(block, 'weight_modifier')
            wm_base_factor = 1.0
            zero_locks: list[dict[str, Any]] = []
            weight_mods: list[dict[str, Any]] = []
            ap_links: list[dict[str, Any]] = []

            if isinstance(wm_block, list):
                bf = resolve_num(get_first(wm_block, 'factor'), local_vars)
                if bf is not None:
                    wm_base_factor = bf
                for mod in get_all(wm_block, 'modifier'):
                    if not isinstance(mod, list):
                        continue
                    f_raw = get_first(mod, 'factor')
                    f_val = resolve_num(f_raw, local_vars)
                    trigs = flatten_triggers(mod)
                    expr = ast_to_expr(mod, 0, scripted_triggers, inline_loader)
                    for tr in trigs:
                        if tr['key'] == 'has_ascension_perk' and not tr['neg']:
                            ap_links.append({'ap_id': tr['val'], 'factor': f_val, 'raw_factor': str(f_raw)})
                    if f_val == 0:
                        zero_locks.append({'expr': expr})
                    elif f_val is not None:
                        weight_mods.append({'factor': f_val, 'raw': str(f_raw), 'expr': expr})

            for tr in pot_triggers:
                if tr['key'] == 'has_ascension_perk' and not tr['neg']:
                    ap_links.append({'ap_id': tr['val'], 'factor': None, 'raw_factor': 'potential'})

            # Auto-detect settled vs nomadic & mech vs bioship from full AST (potential + factor=0 + scripted_triggers + inline_scripts)
            st_map = scripted_triggers or {}
            nomad_mode = infer_binary_mode_from_ast(block, 'is_nomadic', 'nomadic', 'settled', local_vars, st_map, inline_loader)
            ship_mode = infer_binary_mode_from_ast(block, 'country_uses_bio_ships', 'bio', 'mech', local_vars, st_map, inline_loader)

            raw_icon = get_first(block, 'icon')
            icon_rel = icon_resolver.resolve_tech(tid, raw_icon) if icon_resolver else ''

            techs.append({
                'id': tid,
                'kind': 'tech',
                'icon': icon_rel,
                'nomad_mode': nomad_mode,
                'ship_mode': ship_mode,
                'name': loc.get(tid, tid),
                'desc': loc.get(f'{tid}_desc', ''),
                'area': area,
                'tier': tier,
                'category': cat_id,
                'category_name': loc.get(cat_id, cat_id),
                'cost': int(cost_num) if cost_num is not None else 0,
                'weight': round(weight_num * wm_base_factor, 2) if weight_num is not None else 0,
                'is_rare': get_first(block, 'is_rare') == 'yes',
                'is_dangerous': get_first(block, 'is_dangerous') == 'yes',
                'start_tech': get_first(block, 'start_tech') == 'yes',
                'effects': effects,
                'prereq_and': prereq_and,
                'prereq_or_groups': prereq_or_groups,
                'potential_ast': pot_ast,
                'zero_locks': zero_locks,
                'weight_mods': weight_mods,
                'ap_links': ap_links,
                'unlocked_buildings': [],
                'unlocked_items': [],
                'source_file': txt.name,
            })
    return techs


def extract_ascension_perks(root: Path, variables: dict[str, float], loc: dict[str, str], loc_lower: dict[str, str] | None = None, icon_resolver: IconResolver | None = None, scripted_triggers: dict[str, list[Any]] | None = None, inline_loader: InlineScriptLoader | None = None, lang: str = 'zh') -> list[dict[str, Any]]:
    if loc_lower is None:
        loc_lower = build_loc_lower(loc)
    ap_dir = root / 'common' / 'ascension_perks'
    perks: list[dict[str, Any]] = []
    seen: set[str] = set()
    if not ap_dir.exists():
        return perks

    for txt in sorted(ap_dir.glob('*.txt')):
        for it in parse_file(txt):
            if it[0] != 'kv' or not isinstance(it[3], list):
                continue
            apid = it[1]
            if not apid.startswith('ap_') or apid in seen:
                continue
            seen.add(apid)
            block = it[3]

            pot_block = get_first(block, 'potential')
            pos_block = get_first(block, 'possible')
            all_trigs = (flatten_triggers(pot_block) if isinstance(pot_block, list) else []) + \
                        (flatten_triggers(pos_block) if isinstance(pos_block, list) else [])

            req_and: list[str] = []
            req_or: list[str] = []
            excludes: list[str] = []
            req_ap_cnt: int | None = None

            for tr in all_trigs:
                if tr['key'] == 'has_technology' and not tr['neg']:
                    if tr['or']:
                        if tr['val'] not in req_or:
                            req_or.append(tr['val'])
                    else:
                        if tr['val'] not in req_and:
                            req_and.append(tr['val'])
                elif tr['key'] == 'has_ascension_perk' and tr['neg']:
                    if tr['val'] not in excludes:
                        excludes.append(tr['val'])
                elif tr['key'] == 'num_ascension_perks' and tr['op'] in ('>', '>='):
                    try:
                        n = int(float(tr['val']))
                        need = n + 1 if tr['op'] == '>' else n
                        req_ap_cnt = max(req_ap_cnt or 0, need)
                    except ValueError:
                        pass

            effects = extract_effects(block, variables, loc, loc_lower, lang=lang)
            on_en = get_first(block, 'on_enabled')
            if isinstance(on_en, list):
                ct = get_first(on_en, 'custom_tooltip')
                if isinstance(ct, str):
                    txt_ct = loc.get(ct, ct)
                    if txt_ct and txt_ct not in effects:
                        effects.append(txt_ct)

            raw_icon = get_first(block, 'icon')
            icon_rel = icon_resolver.resolve_ascension_perk(apid, raw_icon) if icon_resolver else ''

            st_map = scripted_triggers or {}
            ap_nomad_mode = infer_binary_mode_from_ast(block, 'is_nomadic', 'nomadic', 'settled', variables, st_map, inline_loader)
            ap_ship_mode = infer_binary_mode_from_ast(block, 'country_uses_bio_ships', 'bio', 'mech', variables, st_map, inline_loader)

            perks.append({
                'id': apid,
                'kind': 'ascension',
                'icon': icon_rel,
                'nomad_mode': ap_nomad_mode,
                'ship_mode': ap_ship_mode,
                'name': loc.get(apid, apid),
                'desc': loc.get(f'{apid}_desc', ''),
                'area': 'ascension',
                'tier': 4 if (req_ap_cnt or 0) <= 2 else 5,
                'category': 'ascension_perk',
                'category_name': 'Ascension Perk' if lang == 'en' else '飞升槽位',
                'cost': 0,
                'weight': 0,
                'effects': effects,
                'prereq_and': req_and,
                'prereq_or_groups': [req_or] if req_or else [],
                'excludes_aps': excludes,
                'req_ap_count': req_ap_cnt,
                'potential_ast': ast_to_expr(pot_block, 0, scripted_triggers, inline_loader) if isinstance(pot_block, list) else [],
                'possible_ast': ast_to_expr(pos_block, 0, scripted_triggers, inline_loader) if isinstance(pos_block, list) else [],
                'zero_locks': [],
                'weight_mods': [],
                'unlocked_buildings': [],
                'unlocked_items': [],
                'source_file': txt.name,
            })
    return perks



_COMP_SIZE_LABELS: dict[str, str] = {
    'small': 'S槽', 'medium': 'M槽', 'large': 'L槽', 'extra_large': 'X槽',
    'torpedo': 'G槽', 'point_defence': 'P槽', 'aux': 'A槽', 'titanic': 'T槽',
    'planet_killer': 'W槽', 'starbase': '星基槽',
}
_COMP_SIZE_LABELS_EN: dict[str, str] = {
    'small': 'S', 'medium': 'M', 'large': 'L', 'extra_large': 'X',
    'torpedo': 'G', 'point_defence': 'P', 'aux': 'A', 'titanic': 'T',
    'planet_killer': 'W', 'starbase': 'Starbase',
}


def _fmt_num_compact(val: float) -> str:
    if abs(val - round(val)) < 1e-6:
        return f'{int(round(val)):,}'
    return f'{val:.2f}'.rstrip('0').rstrip('.')


def load_weapon_csv_stats(root: Path) -> dict[str, dict[str, float]]:
    """Auto-load weapon stat tables from common/component_templates/*.csv (semicolon-delimited)."""
    stats_map: dict[str, dict[str, float]] = {}
    cdir = root / 'common' / 'component_templates'
    if not cdir.exists():
        return stats_map
    num_cols = (
        'cost', 'power', 'min_damage', 'max_damage', 'hull_damage', 'shield_damage',
        'shield_penetration', 'armor_damage', 'armor_penetration', 'cooldown',
        'range', 'accuracy', 'tracking', 'size_damage_factor',
    )
    for csv_path in sorted(cdir.glob('*.csv')):
        try:
            lines = csv_path.read_text(encoding='utf-8-sig', errors='replace').splitlines()
        except Exception:
            continue
        header: list[str] | None = None
        for raw_line in lines:
            s = raw_line.strip()
            if not s or s.startswith('#'):
                continue
            parts = [p.strip() for p in s.split(';')]
            if header is None:
                if parts and parts[0].lower() == 'key':
                    header = [p.lower() for p in parts]
                continue
            if not parts or not parts[0]:
                continue
            row_key = parts[0].upper()
            row: dict[str, float] = {}
            for idx, col in enumerate(header):
                if col in num_cols and idx < len(parts) and parts[idx]:
                    try:
                        row[col] = float(parts[idx])
                    except ValueError:
                        pass
            if row and row_key not in stats_map:
                stats_map[row_key] = row
    return stats_map


def _collect_local_vars(ast: list[Any], base_vars: dict[str, float]) -> dict[str, float]:
    local_vars = dict(base_vars)
    for it in ast:
        if it[0] == 'kv' and it[1].startswith('@') and isinstance(it[3], str):
            val = resolve_num(it[3], local_vars)
            if val is not None:
                local_vars[it[1]] = val
    return local_vars


def _expand_inline_recursive(blk: list[Any], inline_loader: InlineScriptLoader | None, depth: int = 0) -> list[Any]:
    if not inline_loader or depth > 4:
        return blk
    out_blk: list[Any] = []
    for entry in blk:
        if entry[0] == 'kv' and entry[1] == 'inline_script':
            expanded = inline_loader.resolve(entry[3])
            if expanded:
                out_blk.extend(_expand_inline_recursive(expanded, inline_loader, depth + 1))
            continue
        if entry[0] == 'kv' and isinstance(entry[3], list) and entry[1] in (
            'resources', 'planet_modifier', 'country_modifier', 'station_modifier',
            'ship_modifier', 'system_modifier', 'modifier', 'triggered_planet_modifier',
            'triggered_country_modifier', 'triggered_station_modifier',
        ):
            out_blk.append((entry[0], entry[1], entry[2], _expand_inline_recursive(entry[3], inline_loader, depth + 1)))
            continue
        out_blk.append(entry)
    return out_blk


def _resolve_resource_label(
    rk: str,
    loc: dict[str, str],
    loc_lower: dict[str, str],
    lang: str = 'zh',
) -> str:
    low = rk.lower()
    for cand in (rk, f'concept_{rk}', f'sr_{rk}', f'resource_{rk}'):
        hit = loc.get(cand) or loc_lower.get(cand.lower())
        if hit and hit.lower() != low:
            return hit
    return humanize_mod_key(rk, lang=lang)


def _extract_resource_entries(
    res_blocks: list[Any],
    local_vars: dict[str, float],
    loc: dict[str, str],
    loc_lower: dict[str, str],
    lang: str = 'zh',
) -> list[str]:
    totals: dict[str, float | None] = {}
    uncond_blocks: list[list[Any]] = []
    cond_blocks: list[list[Any]] = []
    for blk in res_blocks:
        if not isinstance(blk, list):
            continue
        has_trigger = any(x[0] == 'kv' and x[1] in ('trigger', 'potential') for x in blk)
        if has_trigger:
            cond_blocks.append(blk)
        else:
            uncond_blocks.append(blk)

    def _consume(blk: list[Any]) -> None:
        mult = resolve_num(get_first(blk, 'mult'), local_vars)
        if mult is None:
            mult = 1.0
        for item in blk:
            if item[0] != 'kv' or isinstance(item[3], list):
                continue
            rk = item[1]
            if rk in ('trigger', 'potential', 'multiplier', 'mult', 'add', 'base', 'category'):
                continue
            num = resolve_num(item[3], local_vars)
            if num is not None:
                val = num * mult
                if val == 0:
                    continue
                if rk in totals and totals[rk] is not None:
                    totals[rk] = totals[rk] + val
                else:
                    totals[rk] = val
            else:
                totals.setdefault(rk, None)

    for blk in uncond_blocks:
        _consume(blk)
    if not totals:
        for blk in cond_blocks:
            _consume(blk)
            if totals:
                break

    parts: list[str] = []
    for rk, val in list(totals.items())[:5]:
        rlabel = _resolve_resource_label(rk, loc, loc_lower, lang=lang)
        if val is not None:
            parts.append(f'{rlabel} {_fmt_num_compact(val)}')
        else:
            parts.append(rlabel)
    return parts


def _format_resource_group(
    res_blocks: list[Any],
    local_vars: dict[str, float],
    loc: dict[str, str],
    loc_lower: dict[str, str],
    lang: str = 'zh',
) -> str:
    return ' / '.join(_extract_resource_entries(res_blocks, local_vars, loc, loc_lower, lang=lang))


def extract_unlockable_details(
    sub: str,
    eid: str,
    block: list[Any],
    local_vars: dict[str, float],
    loc: dict[str, str],
    loc_lower: dict[str, str],
    weapon_csv: dict[str, dict[str, float]] | None = None,
    cset: str | None = None,
    lang: str = 'zh',
    root: Path | None = None,
) -> dict[str, Any]:
    """Auto-extract compact desc, stats, and localized modifier effects for any Paradox unlockable."""
    is_en = (lang == 'en')
    if root is not None:
        gvars = _get_global_variables(root)
        if gvars:
            merged_vars = dict(gvars)
            if local_vars:
                merged_vars.update(local_vars)
            local_vars = merged_vars
    if block:
        local_vars = _collect_local_vars(block, local_vars)
    size_labels = _COMP_SIZE_LABELS_EN if is_en else _COMP_SIZE_LABELS
    desc = ''
    desc_cands = [
        f'{eid}_desc', f'{eid}_DESC',
        f'sm_{eid}_desc', f'sb_{eid}_desc', f'edict_{eid}_desc',
    ]
    if isinstance(cset, str) and cset:
        desc_cands.extend([f'{cset}_desc', f'{cset}_DESC'])
    for dk in desc_cands:
        dv = loc.get(dk) or loc_lower.get(dk.lower())
        if dv:
            desc = dv.strip()
            if len(desc) > 180:
                desc = desc[:177].rstrip() + '…'
            break

    stats: list[str] = []
    if sub == 'component_templates':
        sz = get_first(block, 'size')
        if isinstance(sz, str) and sz.lower() in size_labels:
            stats.append(f'{"Slot" if is_en else "槽位"} {size_labels[sz.lower()]}')
        csv_row = (weapon_csv or {}).get(eid.upper(), {})

        pwr = resolve_num(get_first(block, 'power'), local_vars)
        if pwr is None and 'power' in csv_row:
            pwr = csv_row['power']
        if pwr is not None and pwr != 0:
            if is_en:
                stats.append(f'Power +{_fmt_num_compact(pwr)}' if pwr > 0 else f'Power -{_fmt_num_compact(abs(pwr))}')
            else:
                stats.append(f'产能 +{_fmt_num_compact(pwr)}' if pwr > 0 else f'耗能 {_fmt_num_compact(abs(pwr))}')

        dmg_blk = get_first(block, 'damage')
        dmin = resolve_num(get_first(dmg_blk, 'min'), local_vars) if isinstance(dmg_blk, list) else None
        dmax = resolve_num(get_first(dmg_blk, 'max'), local_vars) if isinstance(dmg_blk, list) else None
        if dmin is None and 'min_damage' in csv_row:
            dmin = csv_row['min_damage']
        if dmax is None and 'max_damage' in csv_row:
            dmax = csv_row['max_damage']
        if dmin is not None and dmax is not None and (dmin > 0 or dmax > 0):
            stats.append(f'{"Damage" if is_en else "伤害"} {_fmt_num_compact(dmin)}–{_fmt_num_compact(dmax)}')

        rng = resolve_num(get_first(block, 'range'), local_vars)
        if rng is None and 'range' in csv_row:
            rng = csv_row['range']
        if rng is not None and rng > 0:
            stats.append(f'{"Range" if is_en else "射程"} {_fmt_num_compact(rng)}')

        cd = resolve_num(get_first(block, 'cooldown'), local_vars)
        cd_from_csv = False
        if cd is None and 'cooldown' in csv_row:
            cd = csv_row['cooldown']
            cd_from_csv = True
        if cd is not None and cd > 0:
            cd_days = cd / 10.0 if (cd_from_csv or cd >= 15) else cd
            stats.append(f'Cooldown {_fmt_num_compact(cd_days)}d' if is_en else f'冷却 {_fmt_num_compact(cd_days)}天')

        acc = resolve_num(get_first(block, 'accuracy'), local_vars)
        if acc is None and 'accuracy' in csv_row:
            acc = csv_row['accuracy']
        if acc is not None and acc > 0:
            acc_pct = acc * 100 if acc <= 1.0 else acc
            stats.append(f'{"Accuracy" if is_en else "命中"} {_fmt_num_compact(acc_pct)}%')

        trk = resolve_num(get_first(block, 'tracking'), local_vars)
        if trk is None and 'tracking' in csv_row:
            trk = csv_row['tracking']
        if trk is not None and trk > 0:
            trk_pct = trk * 100 if trk <= 1.0 else trk
            stats.append(f'{"Tracking" if is_en else "追踪"} {_fmt_num_compact(trk_pct)}%')

        spen = resolve_num(get_first(block, 'shield_penetration'), local_vars)
        if spen is None and 'shield_penetration' in csv_row:
            spen = csv_row['shield_penetration']
        if spen is not None and spen > 0:
            stats.append(f'{"Shield Pen" if is_en else "穿盾"} {_fmt_num_compact(spen * 100 if spen <= 1.0 else spen)}%')

        apen = resolve_num(get_first(block, 'armor_penetration'), local_vars)
        if apen is None and 'armor_penetration' in csv_row:
            apen = csv_row['armor_penetration']
        if apen is not None and apen > 0:
            stats.append(f'{"Armor Pen" if is_en else "穿甲"} {_fmt_num_compact(apen * 100 if apen <= 1.0 else apen)}%')

        dmg_pairs = (
            (('shield_damage', 'vs Shield'), ('armor_damage', 'vs Armor'), ('hull_damage', 'vs Hull'))
            if is_en else
            (('shield_damage', '对护盾'), ('armor_damage', '对装甲'), ('hull_damage', '对船体'))
        )
        for dmg_k, lbl in dmg_pairs:
            dv = resolve_num(get_first(block, dmg_k), local_vars)
            if dv is None and dmg_k in csv_row:
                dv = csv_row[dmg_k]
            if dv is not None and dv > 0 and abs(dv - 1.0) > 1e-4:
                pct = round((dv - 1.0) * 100, 1)
                sign = '+' if pct > 0 else ''
                stats.append(f'{lbl} {sign}{_fmt_num_compact(pct)}%')

        sr = resolve_num(get_first(block, 'sensor_range'), local_vars)
        if sr is not None and sr > 0:
            stats.append(f'{"Sensor Range" if is_en else "探测范围"} {_fmt_num_compact(sr)}')
        hr = resolve_num(get_first(block, 'hyperlane_range'), local_vars)
        if hr is not None and hr > 0:
            stats.append(f'{"Hyperlane Range" if is_en else "超空间探测"} {_fmt_num_compact(hr)}')
    else:
        for bt_key in ('base_buildtime', 'construction_days', 'build_time'):
            bt = resolve_num(get_first(block, bt_key), local_vars)
            if bt is not None and bt > 0:
                stats.append(f'Build Time {_fmt_num_compact(bt)}d' if is_en else f'耗时 {_fmt_num_compact(bt)}天')
                break
        if sub == 'edicts':
            elen = resolve_num(get_first(block, 'length'), local_vars)
            if elen is not None:
                if is_en:
                    stats.append('Duration Permanent' if elen < 0 else f'Duration {_fmt_num_compact(elen)}d')
                else:
                    stats.append('持续 永久' if elen < 0 else f'持续 {_fmt_num_compact(elen)}天')
        if sub == 'ship_sizes':
            ship_pairs = (
                (('max_hitpoints', 'Hull'), ('size_multiplier', 'Naval Cap'), ('max_speed', 'Speed'), ('evasion', 'Evasion'))
                if is_en else
                (('max_hitpoints', '船体'), ('size_multiplier', '舰容'), ('max_speed', '航速'), ('evasion', '闪避'))
            )
            for sk, slbl in ship_pairs:
                sv = resolve_num(get_first(block, sk), local_vars)
                if sv is not None and sv > 0:
                    if sk == 'evasion':
                        stats.append(f'{slbl} {_fmt_num_compact(sv * 100 if sv <= 1.0 else sv)}%')
                    else:
                        stats.append(f'{slbl} {_fmt_num_compact(sv)}')

    res_block = get_first(block, 'resources')
    if isinstance(res_block, list):
        cost_str = _format_resource_group(get_all(res_block, 'cost'), local_vars, loc, loc_lower, lang=lang)
        if cost_str:
            stats.append(f'{"Cost" if is_en else "造价"}: {cost_str}')
        prod_str = _format_resource_group(get_all(res_block, 'produces'), local_vars, loc, loc_lower, lang=lang)
        if prod_str:
            stats.append(f'{"Produces" if is_en else "产出"}: {prod_str}')
        upk_str = _format_resource_group(get_all(res_block, 'upkeep'), local_vars, loc, loc_lower, lang=lang)
        if upk_str:
            stats.append(f'{"Upkeep" if is_en else "维护"}: {upk_str}')

    def _summarize_potential_tag(pot_blk: Any) -> str:
        if not isinstance(pot_blk, list):
            return ''
        tags: list[str] = []
        neg_cloning = False
        has_only_always = True

        bool_tag_map = {
            'is_regular_empire': ('Regular Empire' if is_en else '普通帝国'),
            'is_gestalt': ('Gestalt' if is_en else '格式塔'),
            'is_machine_empire': ('Machine' if is_en else '机械智能'),
            'is_individual_machine': ('Individualist Machine' if is_en else '个体机械'),
            'is_hive_empire': ('Hive Mind' if is_en else '蜂巢思维'),
            'is_megacorp': ('MegaCorp' if is_en else '巨型企业'),
            'is_corporate_government': ('Corporate' if is_en else '企业政体'),
            'is_democratic_authority': ('Democratic' if is_en else '民主制'),
            'is_wilderness_empire': ('Wilderness' if is_en else '荒野生态'),
            'is_worker_coop_empire': ('Worker Coop' if is_en else '工人合作社'),
            'is_capital': ('Capital' if is_en else '首都'),
            'is_cyber_imperial': ('Cybernetic Imperial' if is_en else '义体帝制'),
            'game_start_auto_mod_empire': ('Auto-Mod Empire' if is_en else '开局自动改造'),
            'has_knights_zone': ('Knights Order' if is_en else '骑士团'),
            'has_cosmic_storms_dlc': ('Cosmic Storms' if is_en else '宇宙风暴DLC'),
        }

        def _walk_pot(blk: list[Any], neg: bool = False) -> None:
            nonlocal neg_cloning, has_only_always
            for item in blk:
                if item[0] != 'kv':
                    continue
                k, val = item[1], item[3]
                if k in ('NOT', 'NOR', 'NAND') and isinstance(val, list):
                    has_only_always = False
                    _walk_pot(val, not neg)
                    continue
                if k in ('AND', 'OR', 'owner', 'owner?', 'planet', 'from', 'root') and isinstance(val, list):
                    _walk_pot(val, neg)
                    continue
                if k == 'exists' or (k == 'always' and val == 'yes'):
                    continue
                has_only_always = False
                if isinstance(val, str):
                    if k == 'has_cloning_tradition':
                        if (val == 'no' and not neg) or (val == 'yes' and neg):
                            neg_cloning = True
                        else:
                            lbl = loc.get('tradition_cloning') or ('Cloning' if is_en else '克隆传统')
                            tags.append(lbl)
                    elif k in ('has_tradition', 'has_active_tradition', 'has_swapped_tradition', 'has_civic', 'has_valid_civic', 'has_origin', 'has_technology', 'has_ascension_perk', 'has_ethic', 'has_authority', 'has_modifier', 'has_active_tenet', 'has_deposit', 'is_planet_class'):
                        if not neg:
                            lbl = loc.get(val) or loc_lower.get(val.lower()) or ''
                            if lbl and len(lbl) <= 24:
                                tags.append(lbl)
                    elif k == 'has_edict' and not neg:
                        lbl = loc.get(f'edict_{val}') or loc.get(val) or ''
                        if lbl and len(lbl) <= 24:
                            tags.append(lbl)
                    elif k == 'capital_tier' and not neg:
                        tags.append(f'Tier {val} Capital' if is_en else f'{val}级首府')
                    elif k == 'has_country_flag' and not neg:
                        if 'clone_army' in val:
                            tags.append('Clone Army' if is_en else '克隆军')
                        elif 'hall_module_propagation' in val:
                            tags.append('Propagation Module' if is_en else '繁衍模块')
                        elif 'virtuality_traditions_unlocked' in val:
                            tags.append('Virtuality' if is_en else '虚拟化')
                        elif 'synth_physical' in val:
                            tags.append('Synthetic Physical' if is_en else '合成物理')
                    elif k == 'has_star_flag' and val == 'storm_system' and not neg:
                        tags.append('Storm System' if is_en else '风暴星系')
                    elif k == 'is_gestalt' and ((val == 'no' and not neg) or (val == 'yes' and neg)):
                        tags.append('Non-Gestalt' if is_en else '非格式塔')
                    elif k in bool_tag_map and val == 'yes' and not neg:
                        tags.append(bool_tag_map[k])

        _walk_pot(pot_blk)
        if has_only_always:
            return ''
        uniq = list(dict.fromkeys(tags))
        if uniq:
            return ' + '.join(uniq[:2])
        if neg_cloning:
            return 'Base' if is_en else '基础'
        return 'Special' if is_en else '特殊条件'

    effects: list[str] = []
    uncond_mod_keys = (
        'modifier', 'planet_modifier', 'country_modifier', 'station_modifier',
        'ship_modifier', 'system_modifier', 'orbit_modifier', 'army_modifier',
    )
    triggered_mod_keys = (
        'triggered_planet_modifier', 'triggered_country_modifier',
        'triggered_station_modifier', 'triggered_system_modifier',
        'triggered_ship_modifier',
    )
    skip_mod_keys = {
        'potential', 'trigger', 'mult', 'multiplier', 'show_only_custom_tooltip',
        'hidden_effect', 'description_parameters', 'text', 'fail_text', 'modifier',
    }
    for mkey in uncond_mod_keys:
        for mblk in get_all(block, mkey):
            if not isinstance(mblk, list):
                continue
            for it in mblk:
                if it[0] != 'kv' or it[1] in skip_mod_keys:
                    continue
                eff = format_modifier_effect(it[1], it[3], local_vars, loc, loc_lower, lang=lang)
                if eff and eff not in effects:
                    effects.append(eff)
                if len(effects) >= 8:
                    break
            if len(effects) >= 8:
                break
        if len(effects) >= 8:
            break

    def _extract_pred_sets(pot_blk: Any) -> tuple[set[tuple[str, str]], set[tuple[str, str]]]:
        pos_p: set[tuple[str, str]] = set()
        neg_p: set[tuple[str, str]] = set()
        if not isinstance(pot_blk, list):
            return pos_p, neg_p

        def _walk(blk: list[Any], neg: bool = False) -> None:
            for item in blk:
                if item[0] != 'kv':
                    continue
                k, val = item[1], item[3]
                if k in ('NOT', 'NOR', 'NAND') and isinstance(val, list):
                    _walk(val, not neg)
                    continue
                if k in ('AND', 'owner', 'owner?', 'planet', 'from', 'root') and isinstance(val, list):
                    _walk(val, neg)
                    continue
                if k == 'OR':
                    continue
                if isinstance(val, str):
                    if val == 'no':
                        (pos_p if neg else neg_p).add((k, 'yes'))
                    elif val == 'yes':
                        (neg_p if neg else pos_p).add((k, 'yes'))
                    else:
                        (neg_p if neg else pos_p).add((k, val))

        _walk(pot_blk)
        return pos_p, neg_p

    if len(effects) < 8:
        trig_records: list[dict[str, Any]] = []
        for mkey in triggered_mod_keys:
            for mblk in get_all(block, mkey):
                if not isinstance(mblk, list):
                    continue
                pot_blk = get_first(mblk, 'potential') or get_first(mblk, 'trigger')
                cond_tag = _summarize_potential_tag(pot_blk) if pot_blk else ''
                pos_p, neg_p = _extract_pred_sets(pot_blk)
                mod_entries = [it for it in mblk if it[0] == 'kv' and it[1] not in skip_mod_keys]
                nested_mod = get_first(mblk, 'modifier')
                if isinstance(nested_mod, list):
                    mod_entries.extend(it for it in nested_mod if it[0] == 'kv' and it[1] not in skip_mod_keys)
                for it in mod_entries:
                    eff = format_modifier_effect(it[1], it[3], local_vars, loc, loc_lower, lang=lang)
                    if not eff:
                        continue
                    # Split formatted effect into label + numeric tail for compact exclusive merging
                    m_val = re.search(r'\s+([+\-]?\d[\d.,]*%?)$', eff)
                    val_str = m_val.group(1) if m_val else ''
                    lbl_str = eff[:m_val.start()].strip() if m_val else eff
                    trig_records.append({
                        'mod_key': it[1],
                        'eff': eff,
                        'lbl': lbl_str,
                        'val': val_str,
                        'tag': cond_tag,
                        'pos': pos_p,
                        'neg': neg_p,
                    })

        # Group mutually-exclusive triggered branches of the same modifier key into one progression line
        used_idx: set[int] = set()
        fallback_special: list[str] = []
        for i, rec in enumerate(trig_records):
            if i in used_idx or len(effects) >= 8:
                continue
            # Find all records with same mod_key that are mutually exclusive with at least one member of the cluster
            cluster = [i]
            changed = True
            while changed:
                changed = False
                for j, other in enumerate(trig_records):
                    if j in used_idx or j in cluster or other['mod_key'] != rec['mod_key']:
                        continue
                    is_mutex = any(
                        bool((trig_records[c]['pos'] & other['neg']) or (trig_records[c]['neg'] & other['pos']))
                        for c in cluster
                    )
                    if is_mutex:
                        cluster.append(j)
                        changed = True

            if len(cluster) >= 2 and all(trig_records[c]['val'] for c in cluster):
                for c in cluster:
                    used_idx.add(c)
                items_c = [trig_records[c] for c in cluster]
                base_tags = {'Base', '基础'}
                items_c.sort(key=lambda x: (0 if x['tag'] in base_tags else 1, len(x['pos']), x['val']))
                primary = items_c[0]
                rest = items_c[1:]
                # Deduplicate identical tag+val pairs
                seen_tv: set[tuple[str, str]] = set()
                parts_str: list[str] = []
                for r_it in rest:
                    tv = (r_it['tag'], r_it['val'])
                    if tv in seen_tv:
                        continue
                    seen_tv.add(tv)
                    parts_str.append(f"{r_it['tag']}: {r_it['val']}" if r_it['tag'] else r_it['val'])
                if parts_str:
                    joined = ' / '.join(parts_str)
                    if primary['tag'] and primary['tag'] not in base_tags:
                        merged = (
                            f"[{primary['tag']}] {primary['eff']} ({joined})"
                            if is_en
                            else f"[{primary['tag']}] {primary['eff']}（{joined}）"
                        )
                    else:
                        merged = (
                            f"{primary['eff']} ({joined})"
                            if is_en
                            else f"{primary['eff']}（{joined}）"
                        )
                else:
                    merged = primary['eff']
                if merged not in effects:
                    effects.append(merged)
            else:
                used_idx.add(i)
                if rec['tag'] in ('Special', '特殊条件'):
                    fallback_special.append(f"[{rec['tag']}] {rec['eff']}")
                else:
                    tagged = f"[{rec['tag']}] {rec['eff']}" if rec['tag'] else rec['eff']
                    if tagged not in effects:
                        effects.append(tagged)

        if not effects and fallback_special:
            for sp in fallback_special:
                if sp not in effects:
                    effects.append(sp)
                if len(effects) >= 8:
                    break

    # Custom tooltips in effect / on_finished / on_built / triggered_desc blocks
    if len(effects) < 8:
        for ekey in ('effect', 'on_finished', 'on_built', 'triggered_desc'):
            for eblk in get_all(block, ekey):
                if not isinstance(eblk, list):
                    continue
                for tk in ('custom_tooltip', 'text'):
                    for tv in get_all(eblk, tk):
                        if isinstance(tv, str):
                            txt = loc.get(tv) or loc_lower.get(tv.lower())
                            if txt:
                                txt = txt.strip()
                                if len(txt) > 120:
                                    txt = txt[:117].rstrip() + '…'
                                if txt not in effects:
                                    effects.append(txt)
                        if len(effects) >= 8:
                            break
                if len(effects) >= 8:
                    break

    out: dict[str, Any] = {}
    if desc:
        out['desc'] = desc
    if stats:
        out['stats'] = stats[:8]
    if effects:
        out['effects'] = effects[:8]
    return out

def extract_buildings(
    root: Path,
    loc: dict[str, str],
    icon_resolver: IconResolver | None = None,
    variables: dict[str, float] | None = None,
    loc_lower: dict[str, str] | None = None,
    inline_loader: InlineScriptLoader | None = None,
    lang: str = 'zh',
) -> list[dict[str, Any]]:
    if loc_lower is None:
        loc_lower = build_loc_lower(loc)
    base_vars = variables if variables is not None else _get_global_variables(root)
    bld_dir = root / 'common' / 'buildings'
    buildings: list[dict[str, Any]] = []
    seen: set[str] = set()
    if not bld_dir.exists():
        return buildings

    for txt in sorted(bld_dir.glob('*.txt')):
        ast = parse_file(txt)
        local_vars = _collect_local_vars(ast, base_vars)
        for it in ast:
            if it[0] != 'kv' or not isinstance(it[3], list):
                continue
            bid = it[1]
            if not bid.startswith('building_') or bid in seen:
                continue
            seen.add(bid)
            block = _expand_inline_recursive(it[3], inline_loader)

            prereq_and, _ = parse_prerequisites_block(get_first(block, 'prerequisites'))
            show_in = get_first(block, 'show_in_tech')
            if isinstance(show_in, str) and show_in.startswith('tech_') and show_in not in prereq_and:
                prereq_and.append(show_in)
            upgrades = get_bare_list(get_first(block, 'upgrades'))

            res_block = get_first(block, 'resources')
            produces: list[str] = []
            upkeep: list[str] = []
            if isinstance(res_block, list):
                produces = _extract_resource_entries(get_all(res_block, 'produces'), local_vars, loc, loc_lower, lang=lang)
                upkeep = _extract_resource_entries(get_all(res_block, 'upkeep'), local_vars, loc, loc_lower, lang=lang)

            raw_icon = get_first(block, 'icon')
            icon_rel = icon_resolver.resolve_building(bid, raw_icon) if icon_resolver else ''
            details = extract_unlockable_details('buildings', bid, block, local_vars, loc, loc_lower, lang=lang, root=root)

            b_obj: dict[str, Any] = {
                'id': bid,
                'name': loc.get(bid, bid),
                'icon': icon_rel,
                'prerequisites': prereq_and,
                'upgrades': upgrades,
                'produces': produces,
                'upkeep': upkeep,
                'source_file': txt.name,
            }
            b_obj.update(details)
            buildings.append(b_obj)
    return buildings



_ROMAN_LEVEL_MAP = {'1': ' I', '2': ' II', '3': ' III', '4': ' IV', '5': ' V'}
_COND_LOC_SKIP_VALS = {
    'yes', 'no', 'true', 'false', 'root', 'prev', 'from', 'this', 'owner',
    'planet', 'country', 'leader', 'pop', 'species', 'fleet', 'ship', 'system',
    'starbase', 'none', 'all', 'any', '...',
}


_CJK_RE = re.compile(r'[\u4e00-\u9fff]')
_BOOK_TITLE_RE = re.compile(r'《([^》]+)》')


def _extract_dlc_trigger_targets(scripted_triggers: dict[str, list[Any]] | None) -> dict[str, list[str]]:
    """Extract mapping from scripted trigger name (e.g. has_force_of_will_dlc) to host_has_dlc values."""
    mapping: dict[str, list[str]] = {}
    if not scripted_triggers:
        return mapping

    def _collect_hosts(blk: Any, acc: list[str]) -> None:
        if not isinstance(blk, list):
            return
        for it in blk:
            if it[0] != 'kv':
                continue
            if it[1] == 'host_has_dlc' and isinstance(it[3], str):
                val = it[3].strip().strip('"')
                if val and val not in acc:
                    acc.append(val)
            elif isinstance(it[3], list):
                _collect_hosts(it[3], acc)

    for tname, tbody in scripted_triggers.items():
        hosts: list[str] = []
        _collect_hosts(tbody, hosts)
        if hosts:
            mapping[tname.lower()] = hosts
    return mapping


def resolve_dlc_loc_name(
    key_or_val: str,
    loc: dict[str, str],
    loc_lower: dict[str, str],
    lang: str = 'zh',
    dlc_targets: dict[str, list[str]] | None = None,
) -> str | None:
    """Resolve a DLC trigger key (has_*_dlc) or host_has_dlc string from vanilla bilingual localisation."""
    raw = str(key_or_val or '').strip().strip('"')
    if not raw:
        return None
    low = raw.lower()
    is_zh = (lang != 'en')

    slugs: list[str] = []
    def _add_slug(s: str) -> None:
        norm = re.sub(r'[^a-z0-9]+', '_', s.lower()).strip('_')
        if norm and norm not in slugs:
            slugs.append(norm)
        for suffix in ('_story_pack', '_species_pack', '_species_portrait', '_pack', '_dlc'):
            if norm.endswith(suffix):
                short = norm[:-len(suffix)].strip('_')
                if short and short not in slugs:
                    slugs.append(short)
        if norm.startswith('the_'):
            short = norm[4:].strip('_')
            if short and short not in slugs:
                slugs.append(short)
        compact = norm.replace('_', '')
        if compact and compact not in slugs:
            slugs.append(compact)

    # Trigger key slug (e.g. has_force_of_will_dlc -> force_of_will)
    if low.startswith('has_'):
        stripped = re.sub(r'^has_', '', low)
        stripped = re.sub(r'_dlc$', '', stripped)
        _add_slug(stripped)
        if dlc_targets and low in dlc_targets:
            for hv in dlc_targets[low]:
                _add_slug(hv)
    else:
        _add_slug(raw)
        # Reverse-link host_has_dlc value (e.g. "Willpower") to its scripted trigger slug (e.g. force_of_will)
        if dlc_targets:
            for tname, hlist in dlc_targets.items():
                if len(hlist) == 1 and hlist[0].lower() == low:
                    tstripped = re.sub(r'^has_', '', tname)
                    tstripped = re.sub(r'_dlc$', '', tstripped)
                    _add_slug(tstripped)

    # Also handle common Paradox shorthand slugs (distar -> distant_stars, ancrel -> ancient_relics, paragon -> galactic_paragons)
    alias_expansions = {
        'distar': 'distant_stars',
        'ancrel': 'ancient_relics',
        'paragon': 'galactic_paragons',
        'paragons': 'galactic_paragons',
    }
    for s in list(slugs):
        if s in alias_expansions:
            _add_slug(alias_expansions[s])

    def _lookup_key(k: str) -> str | None:
        v = loc.get(k) or loc_lower.get(k.lower())
        if not v:
            return None
        v = COLOR_STRIP_RE.sub('', v).strip()
        if not v or len(v) > 64:
            return None
        return v

    # Collect ordered candidates from vanilla loc keys (preferring CJK in zh mode)
    cjk_hits: list[str] = []
    ascii_hits: list[str] = []

    def _record(val: str | None) -> None:
        if not val:
            return
        if _CJK_RE.search(val):
            if val not in cjk_hits:
                cjk_hits.append(val)
        else:
            if val not in ascii_hits:
                ascii_hits.append(val)

    for s in slugs:
        # 1. Explicit DLC title keys (e.g. SHROUD_TITLE, INFERNALS_TITLE, FORCEOFWILL_TITLE)
        _record(_lookup_key(f'{s.upper()}_TITLE'))
        # 2. Recommendation descriptions containing 《...》 in Simplified Chinese
        if is_zh:
            rec = loc.get(f'DLC_{s.upper()}_RECOMMENDATION_DESC') or loc_lower.get(f'dlc_{s}_recommendation_desc')
            if rec:
                m_bt = _BOOK_TITLE_RE.search(COLOR_STRIP_RE.sub('', rec))
                if m_bt:
                    _record(m_bt.group(1).strip())
        # 3. Direct or Ascension Perk / concept keys (e.g. ap_force_of_will -> Force of Will, willpower -> Willpower)
        _record(_lookup_key(f'ap_{s}'))
        _record(_lookup_key(f'dlc_{s}'))
        _record(_lookup_key(s))

    if is_zh:
        if cjk_hits:
            return cjk_hits[0]
        return ascii_hits[0] if ascii_hits else None
    # English mode: prefer canonical host_has_dlc title when present, else loc title
    if ascii_hits:
        return ascii_hits[0]
    if dlc_targets and low in dlc_targets and len(dlc_targets[low]) == 1:
        return dlc_targets[low][0]
    return None


def lookup_cond_loc_value(
    token: str,
    loc: dict[str, str],
    loc_lower: dict[str, str],
    trigger_key: str = '',
    lang: str = 'zh',
    dlc_targets: dict[str, list[str]] | None = None,
) -> str | None:
    """Resolve a Paradox trigger argument/identifier to Simplified Chinese from vanilla loc."""
    raw = str(token or '').strip().strip('"')
    if not raw or raw.startswith('@'):
        return None
    low = raw.lower()
    if low in _COND_LOC_SKIP_VALS:
        return None
    try:
        float(raw)
        return None
    except ValueError:
        pass

    tk = (trigger_key or '').strip().lower()
    candidates: list[str] = [raw]

    if tk == 'host_has_dlc' or (not tk and (low.endswith('_dlc') or (dlc_targets and low in dlc_targets))):
        dlc_hit = resolve_dlc_loc_name(raw, loc, loc_lower, lang=lang, dlc_targets=dlc_targets)
        if dlc_hit:
            return dlc_hit
    if tk in ('has_modifier', 'has_country_modifier', 'has_planet_modifier', 'modifier'):
        candidates.extend([f'mod_{raw}', f'{raw}_name'])
    elif tk in ('trait', 'has_trait', 'has_leader_trait', 'has_species_trait'):
        candidates.extend([f'leader_trait_{raw}', f'trait_{raw}'])
    elif tk in ('has_civic', 'has_valid_civic'):
        candidates.append(f'civic_{raw}')
    elif tk == 'has_ethic':
        candidates.append(f'ethic_{raw}')
    elif tk == 'has_origin':
        candidates.append(f'origin_{raw}')
    elif tk == 'has_authority':
        candidates.append(f'auth_{raw}')
    elif tk in ('has_tradition', 'has_active_tradition', 'has_swapped_tradition', 'has_tradition_category'):
        candidates.extend([f'tr_{raw}', f'tradition_{raw}'])
        m_tr = re.match(r'^tr_(.+?)_(adopt|finish)$', raw)
        if m_tr:
            candidates.append(f'tradition_{m_tr.group(1)}')
    elif tk == 'has_policy_flag':
        candidates.extend([f'policy_flag_{raw}', f'policy_{raw}', f'{raw}_name'])
    elif tk in ('has_resource', 'has_strategic_resource', 'type', 'resource'):
        candidates.extend([f'sr_{raw}', f'resource_{raw}'])
    elif tk in ('has_building', 'has_building_construction'):
        candidates.append(f'building_{raw}')
    elif tk == 'has_district':
        candidates.append(f'district_{raw}')
    elif tk == 'has_edict':
        candidates.append(f'edict_{raw}')
    elif tk in ('size', 'starbase_size'):
        candidates.append(f'starbase_{raw}')
    elif tk == 'has_deposit':
        candidates.append(f'd_{raw}')
    else:
        candidates.extend([
            f'mod_{raw}', f'edict_{raw}', f'policy_flag_{raw}', f'sr_{raw}',
            f'civic_{raw}', f'ethic_{raw}', f'origin_{raw}', f'auth_{raw}',
            f'tr_{raw}', f'building_{raw}', f'district_{raw}', f'job_{raw}',
        ])

    def _pick(key_cand: str) -> str | None:
        v = loc.get(key_cand) or loc_lower.get(key_cand.lower())
        if not v:
            return None
        v = COLOR_STRIP_RE.sub('', v).strip()
        if not v or len(v) > 64 or v.lower() == key_cand.lower() or re.search(r'\$[A-Z0-9_]+(?:\|[^$]+)?\$', v):
            return None
        return v

    for cand in candidates:
        hit = _pick(cand)
        if hit:
            return hit

    # Handle leveled traits like leader_trait_expertise_statecraft_2 -> Expertise: Statecraft II
    m = re.match(r'^(.+)_([1-5])$', raw)
    if m:
        base, lvl = m.group(1), m.group(2)
        base_hit = _pick(base)
        if base_hit:
            return f'{base_hit}{_ROMAN_LEVEL_MAP.get(lvl, "")}'

    return None


def extract_cond_loc_map(
    all_nodes: list[dict[str, Any]],
    loc: dict[str, str],
    loc_lower: dict[str, str],
    lang: str = 'zh',
    scripted_triggers: dict[str, list[Any]] | None = None,
) -> dict[str, str]:
    """Collect a compact bilingual localization map for all identifiers used in node AST conditions."""
    cond_loc: dict[str, str] = {}
    dlc_targets = _extract_dlc_trigger_targets(scripted_triggers)
    logic_keys = {'AND', 'OR', 'NOT', 'NOR', 'NAND', 'LIMIT', 'IF', 'ELSE_IF', 'ELSE', 'CUSTOM_TOOLTIP'}
    kv_re = re.compile(r'^([A-Za-z0-9_.\-:]+)\s*(?:=|!=|>=|<=|>|<)\s*(.+)$')

    def _try_store(val: str, trigger_key: str = '') -> None:
        tok = str(val or '').strip().strip('"')
        if not tok or tok in cond_loc:
            return
        hit = lookup_cond_loc_value(tok, loc, loc_lower, trigger_key, lang=lang, dlc_targets=dlc_targets)
        if hit:
            cond_loc[tok] = hit

    def _walk(expr: Any, parent_key: str = '') -> None:
        if isinstance(expr, str):
            m = kv_re.match(expr.strip())
            if m:
                k, v = m.group(1).strip(), m.group(2).strip().strip('"')
                _try_store(v, k)
                if k.upper() not in logic_keys:
                    _try_store(k, '')
            else:
                _try_store(expr.strip(), parent_key)
        elif isinstance(expr, list):
            for item in expr:
                _walk(item, parent_key)
        elif isinstance(expr, dict):
            for k, v in expr.items():
                if k.upper() not in logic_keys:
                    _try_store(k, '')
                _walk(v, k)

    for n in all_nodes:
        _walk(n.get('potential_ast'))
        _walk(n.get('possible_ast'))
        for z in n.get('zero_locks') or []:
            _walk(z.get('expr'))
        for wm in n.get('weight_mods') or []:
            _walk(wm.get('expr'))

    # Ensure all single-DLC scripted triggers and their host_has_dlc strings are localized
    for tname, hlist in dlc_targets.items():
        if len(hlist) == 1:
            _try_store(tname, '')
            _try_store(hlist[0], 'host_has_dlc')

    return cond_loc



LANG_REGISTRY: dict[str, dict[str, Any]] = {
    'english': {'code': 'en', 'label': 'English', 'htmlLang': 'en', 'prefixes': ['en'], 'order': 0},
    'simp_chinese': {'code': 'zh', 'label': '简体中文', 'htmlLang': 'zh-CN', 'prefixes': ['zh'], 'order': 1},
    'japanese': {'code': 'ja', 'label': '日本語', 'htmlLang': 'ja', 'prefixes': ['ja'], 'order': 2},
    'korean': {'code': 'ko', 'label': '한국어', 'htmlLang': 'ko', 'prefixes': ['ko'], 'order': 3},
    'russian': {'code': 'ru', 'label': 'Русский', 'htmlLang': 'ru', 'prefixes': ['ru'], 'order': 4},
    'german': {'code': 'de', 'label': 'Deutsch', 'htmlLang': 'de', 'prefixes': ['de'], 'order': 5},
    'french': {'code': 'fr', 'label': 'Français', 'htmlLang': 'fr', 'prefixes': ['fr'], 'order': 6},
    'spanish': {'code': 'es', 'label': 'Español', 'htmlLang': 'es', 'prefixes': ['es'], 'order': 7},
    'polish': {'code': 'pl', 'label': 'Polski', 'htmlLang': 'pl', 'prefixes': ['pl'], 'order': 8},
    'braz_por': {'code': 'pt-BR', 'label': 'Português (BR)', 'htmlLang': 'pt-BR', 'prefixes': ['pt'], 'order': 9},
}

AREA_LABELS_I18N: dict[str, dict[str, str]] = {
    'en': {'physics': 'Physics', 'society': 'Society', 'engineering': 'Engineering', 'ascension': 'Ascension'},
    'zh': {'physics': '物理学', 'society': '社会学', 'engineering': '工程学', 'ascension': '飞升槽'},
    'ja': {'physics': '物理学', 'society': '社会学', 'engineering': '工学', 'ascension': 'アセンション'},
    'ko': {'physics': '물리학', 'society': '사회학', 'engineering': '공학', 'ascension': '승천'},
    'ru': {'physics': 'Физика', 'society': 'Социология', 'engineering': 'Инженерия', 'ascension': 'Вознесение'},
    'de': {'physics': 'Physik', 'society': 'Sozialforschung', 'engineering': 'Ingenieurwesen', 'ascension': 'Aufstieg'},
    'fr': {'physics': 'Physique', 'society': 'Société', 'engineering': 'Ingénierie', 'ascension': 'Ascension'},
    'es': {'physics': 'Física', 'society': 'Sociedad', 'engineering': 'Ingeniería', 'ascension': 'Ascensión'},
    'pl': {'physics': 'Fizyka', 'society': 'Społeczeństwo', 'engineering': 'Inżynieria', 'ascension': 'Wniebowstąpienie'},
    'pt-BR': {'physics': 'Física', 'society': 'Sociedade', 'engineering': 'Engenharia', 'ascension': 'Ascensão'},
}

UI_I18N_BASE: dict[str, dict[str, str]] = {'en': {'pageTitle': 'Stellaris v4.6.1 Full Tech Tree & Ascension Graph (Auto-Parsed from Vanilla Scripts)', 'bootTitle': 'Stellaris Tech Tree & Ascension Graph', 'bootSub': 'Initializing vanilla tech topology & localization dictionary', 'bootLoad': 'Loading tech tree data...', 'bootIndex': 'Building dependency & localization indexes...', 'bootLayout': 'Laying out tech tree canvas...', 'bootEdges': 'Rendering edges & fitting viewport...', 'bootDone': 'Ready', 'bootFallbackDone': 'Initialized', 'navPortal': '← Portal', 'navTech': '★ Stellaris Tech Tree', 'navSubtitle': 'Auto-parsed from vanilla scripts · Offline ready', 'brandTitle': 'Stellaris v4.6.1 · Tech Tree & Ascension Graph', 'tabEng': '⚙️ Engineering', 'tabPhy': '⚛️ Physics', 'tabSoc': '🧬 Society', 'tabAsc': '⭐ Ascension Perks', 'focusOnlyOn': '🌐 Back to Full Tree', 'focusOnlyOff': '🎯 Focus Lineage Subgraph', 'searchPlaceholder': 'Search {n} techs / perks / effects (Name / ID)...', 'searchNoMatch': 'No matching nodes under current filters', 'clearSel': 'Clear', 'legendOrtho': 'Primary Ortho Line', 'legendGlow': 'Hover / Active Glow', 'legendOr': 'OR Prereq (Dashed)', 'legendCross': 'Cross-Discipline', 'legendApBoost': 'AP Weight Boost', 'legendRare': 'Rare Tech', 'legendDangerous': 'Dangerous Tech', 'centerSel': 'Center', 'fitScreen': 'Fit Tree', 'closeBtn': '✕ Close', 'jsonTitlePrefix': 'Parsed Vanilla Script JSON: ', 'footerDisclaimer': 'Unofficial fan tool · Stellaris game data & icons © Paradox Interactive AB', 'metaSub': '{ver} · {tech} Techs / {ap} Ascension Perks / {bld} Buildings / {edge} Edges (Full Tree + Lineage Focus)', 'areaZoneSuffix': ' Categories', 'allCount': 'All ({n})', 'empireMode': 'Empire', 'empSettled': '🏛️ Settled', 'empNomadic': '🚀 Nomadic', 'empAll': 'All', 'shipLabel': 'Ships', 'shipAll': 'All Ships', 'shipMech': 'Mechanical', 'shipBio': 'Bio-Ships', 'quickJump': 'Quick Jump', 'badgeNomadCompact': '🚀Nomad', 'badgeNomadFull': '🚀 Nomadic Only', 'badgeNomadTitle': 'Available to nomadic empires only', 'badgeSettledCompact': '🏛️Settled', 'badgeSettledFull': '🏛️ Settled Only', 'badgeSettledTitle': 'Available to settled empires only', 'badgeBioCompact': '🧬Bio', 'badgeBioFull': '🧬 Bio-Ship Only', 'badgeBioTitle': 'Available to bio-ship empires only', 'badgeMechCompact': '⚙️Mech', 'badgeMechFull': '⚙️ Mech-Ship Only', 'badgeMechTitle': 'Available to mechanical-ship empires only', 'pillHover': 'Hover Preview', 'pillSelected': 'Selected', 'pillApBoost': 'AP Boost', 'pillOr': 'OR Choice', 'pillCrossOut': 'Cross-Area Unlock', 'pillDown': 'Follow-up', 'pillCrossIn': 'Cross-Area Prereq', 'pillAndIn': 'AND Prereq', 'jumpToTitle': 'Smooth pan to "{name}"', 'backPillPrefix': '← Back: ', 'backPillTitle': 'Smooth pan back to "{name}"', 'crossJumpLeft': '← Go to {area}', 'crossJumpRight': 'Go to {area} →', 'crossJumpTitle': 'Switch to {area} and center on "{name}"', 'returnBtnTitle': 'Smooth pan back to previous view', 'returnPrefix': '↩ Back: ', 'returnClearTitle': 'Clear return stack', 'zoneCrossInBadge': 'Prereq', 'zoneCrossInTitle': 'Cross-Discipline Prereqs', 'zoneTierTitle': 'Tier T{t}', 'zoneCrossOutBadge': 'Next', 'zoneCrossOutTitle': 'Cross-Discipline Unlocks', 'countItems': '{n} items', 'countTechs': '{n} techs', 'subCols': '{n} cols', 'isolatedBadge': 'Isolated', 'isolatedTitle': 'Isolated Techs · No Prereqs or Follow-ups (Aligned T0→T5 · Grouped by Category)', 'levelMain': 'Level L{r} (Tier T{r})', 'levelDeep': 'Level L{r} (Deepened)', 'cardUnlockBld': '🏛️ Unlocks {name}', 'cardUnlockBldMore': ' +{n} more', 'cardUnlockItem': 'Unlocks {type}: {name}', 'cardUnlockItemMore': ' +{n} more', 'cardFallbackDesc': 'Click to view unlocks & conditions', 'tagDangerous': 'Dangerous', 'tagRare': 'Rare', 'tagRareFull': 'Rare Tech', 'tagDangerousFull': 'Dangerous Tech', 'tagReqAp': 'Req ≥{n} APs', 'costAsc': 'Perk', 'costStart': 'Start', 'drawerFocusOn': '🌐 Back to Full Tree', 'drawerFocusOff': '🎯 Focus This Node Lineage', 'drawerSwitchArea': '↗ Switch to {label} {kind}', 'drawerSwitchView': 'View', 'drawerSwitchDisc': 'Tree', 'secEffects': '✨ Effects & Modifiers (From Vanilla Scripts)', 'secEffectsFallback': 'This technology primarily unlocks ship components, megastructures, resolutions, or follow-up techs (see below).', 'secUnlocks': '🔓 Unlocked Buildings / Components / Districts / Megastructures', 'upkeepLabel': 'Upkeep', 'typeBuilding': 'Building', 'typeUnlock': 'Unlock', 'kpiCost': 'Research Cost', 'kpiBaseWeight': 'Base Weight', 'kpiSimWeight': 'Sim Weight', 'secPrereq': 'Prerequisites (AND + OR)', 'noAndPrereq': 'No direct AND prerequisites', 'orGroupTitle': '◇ OR Group #{i} (Any One)', 'locate': 'Locate', 'locateTitle': 'Smooth pan to "{name}"', 'secEligibility': 'Draw Eligibility & Restrictions', 'zLockCount': '{n} Disable Rules', 'condSpawn': '• Spawn Requirements', 'condNoLimit': '• No special empire/origin restrictions; available to standard empires', 'condPossible': '• Activation Requirements', 'condZeroLock': '🚫 Cannot Be Drawn (Weight ×0)', 'rawCondSummary': 'View Raw Vanilla Script Conditions (Advanced)', 'secWeightMods': 'Draw Weight Modifiers (Check to Simulate)', 'mutexTitle': 'Mutually exclusive ethic axis or Gestalt; checking auto-unchecks conflicts', 'mutexPrefix': 'Exclusive · ', 'secDownstream': 'Direct Downstream Unlocks ({n})', 'downstreamSub': 'Follow-up Tech / AP', 'noDownstream': 'No downstream dependencies', 'edgeAnd': 'AND Prerequisite', 'edgeOr': 'OR Prerequisite (Any One)', 'edgeApPot': 'Ascension Perk Hard Unlock', 'edgeApBoost': 'Ascension Perk Weight Boost'}, 'zh': {'pageTitle': 'Stellaris v4.6.1 全量科技树与飞升传导图谱（原版脚本自动解析）', 'bootTitle': 'Stellaris 科技树与飞升传导图谱', 'bootSub': '正在初始化原版科技拓扑与双语词典', 'bootLoad': '正在载入科技树数据...', 'bootIndex': '正在建立依赖与本地化索引...', 'bootLayout': '正在排版科技树画布...', 'bootEdges': '正在绘制连线与视口适配...', 'bootDone': '渲染完成', 'bootFallbackDone': '初始化完成', 'navPortal': '← 总入口', 'navTech': '★ 群星科技树', 'navSubtitle': '原版脚本自动解析 · 支持离线打开', 'brandTitle': 'Stellaris v4.6.1 · 完整科技树与飞升传导图谱', 'tabEng': '⚙️ 工程学完整树', 'tabPhy': '⚛️ 物理学完整树', 'tabSoc': '🧬 社会学完整树', 'tabAsc': '⭐ 飞升与前置树', 'focusOnlyOn': '🌐 返回完整学科树', 'focusOnlyOff': '🎯 仅看当前传导子图', 'searchPlaceholder': '搜全部 {n} 项科技/飞升/效果（支持中/英/ID）...', 'searchNoMatch': '当前筛选模式下无匹配节点', 'clearSel': '清除高亮', 'legendOrtho': '主干直角折线', 'legendGlow': '悬停/选中发光曲线', 'legendOr': 'OR 任选虚线', 'legendCross': '跨学科曲线', 'legendApBoost': '飞升加权', 'legendRare': '稀有科技', 'legendDangerous': '危险科技', 'centerSel': '定位选中', 'fitScreen': '适应全树', 'closeBtn': '✕ 关闭', 'jsonTitlePrefix': '原版脚本解析结果：', 'footerDisclaimer': '非官方粉丝工具 · Stellaris 数据与图标版权归 Paradox Interactive AB 所有', 'metaSub': '{ver} · 自动解析 {tech} 科技 / {ap} 飞升 / {bld} 建筑 / {edge} 边（支持整树分区 + 传导聚焦）', 'areaZoneSuffix': '分区', 'allCount': '全部 ({n})', 'empireMode': '帝国形态', 'empSettled': '🏛️ 定居帝国', 'empNomadic': '🚀 非定居/游牧', 'empAll': '全部', 'shipLabel': '舰船', 'shipAll': '全舰船', 'shipMech': '机械舰', 'shipBio': '生物舰', 'quickJump': '速查', 'badgeNomadCompact': '🚀游牧', 'badgeNomadFull': '🚀 仅游牧', 'badgeNomadTitle': '仅非定居/游牧帝国可研发', 'badgeSettledCompact': '🏛️定居', 'badgeSettledFull': '🏛️ 仅定居', 'badgeSettledTitle': '仅定居帝国可研发', 'badgeBioCompact': '🧬生物舰', 'badgeBioFull': '🧬 仅生物舰', 'badgeBioTitle': '仅生物舰体系可研发', 'badgeMechCompact': '⚙️机械舰', 'badgeMechFull': '⚙️ 仅机械舰', 'badgeMechTitle': '仅机械舰体系可研发', 'pillHover': '悬停预览', 'pillSelected': '当前选中', 'pillApBoost': '飞升加权', 'pillOr': 'OR 任选', 'pillCrossOut': '跨学科后续', 'pillDown': '后续解锁', 'pillCrossIn': '跨学科前置', 'pillAndIn': 'AND 前置', 'jumpToTitle': '平滑滑动到「{name}」', 'backPillPrefix': '← 返回: ', 'backPillTitle': '平滑滑动返回「{name}」', 'crossJumpLeft': '← 前往{area}', 'crossJumpRight': '前往{area} →', 'crossJumpTitle': '切换到「{area}」并平滑定位到「{name}」', 'returnBtnTitle': '平滑滑回原视角', 'returnPrefix': '↩ 返回：', 'returnClearTitle': '清空返回栈', 'zoneCrossInBadge': '前置', 'zoneCrossInTitle': '跨学科前置', 'zoneTierTitle': '阶层 T{t}', 'zoneCrossOutBadge': '后续', 'zoneCrossOutTitle': '跨学科后续', 'countItems': '{n} 项', 'countTechs': '{n} 项科技', 'subCols': '{n}子列', 'isolatedBadge': '独立分区', 'isolatedTitle': '独立科技 · 无前置与后续（对齐 T0→T5 阶层 · 按小类分组）', 'levelMain': '层级 L{r}（T{r} 主层）', 'levelDeep': '层级 L{r}（同阶深化解锁）', 'cardUnlockBld': '🏛️ 解锁 {name}', 'cardUnlockBldMore': ' 等{n}座', 'cardUnlockItem': '解锁{type}：{name}', 'cardUnlockItemMore': ' 等{n}项', 'cardFallbackDesc': '点击查看解锁与条件', 'tagDangerous': '危险', 'tagRare': '稀有', 'tagRareFull': '稀有科技', 'tagDangerousFull': '危险科技', 'tagReqAp': '需 ≥{n} 飞升槽', 'costAsc': '飞升', 'costStart': '初始', 'drawerFocusOn': '🌐 回到整棵科技树', 'drawerFocusOff': '🎯 仅看本节点传导子图', 'drawerSwitchArea': '↗ 切换到「{label}」{kind}查看', 'drawerSwitchView': '视图', 'drawerSwitchDisc': '学科', 'secEffects': '✨ 研发效果与数值加成（原版脚本提取）', 'secEffectsFallback': '此科技主要作为舰船组件 / 巨构 / 决议或后续科技的前置解锁条件（见下方下游解锁）。', 'secUnlocks': '🔓 解锁建筑 / 组件 / 区划 / 巨构 / 决议', 'upkeepLabel': '维护', 'typeBuilding': '建筑', 'typeUnlock': '解锁', 'kpiCost': '解析科研点', 'kpiBaseWeight': '基础权重', 'kpiSimWeight': '模拟权重', 'secPrereq': '前置条件（AND 硬前置 + OR 分支）', 'noAndPrereq': '无直接 AND 前置', 'orGroupTitle': '◇ OR 前置组 #{i}（任选其一）', 'locate': '定位', 'locateTitle': '平滑定位到「{name}」', 'secEligibility': '抽取资格与限制说明', 'zLockCount': '{n} 条禁用规则', 'condSpawn': '• 出现要求', 'condNoLimit': '• 无特殊政体/起源限制，常规帝国均可刷出', 'condPossible': '• 激活门槛', 'condZeroLock': '🚫 无法抽到（权重归零）', 'rawCondSummary': '查看原版脚本原始条件（进阶）', 'secWeightMods': '抽卡权重修正因子（勾选实时测算）', 'mutexTitle': '同思潮轴或格式塔互斥，勾选时自动取消冲突项', 'mutexPrefix': '互斥单选 · ', 'secDownstream': '直接下游解锁（{n} 项）', 'downstreamSub': '后续科技/飞升', 'noDownstream': '无更下游依赖节点', 'edgeAnd': 'AND 硬前置', 'edgeOr': 'OR 任选其一前置', 'edgeApPot': '飞升 potential 硬解锁', 'edgeApBoost': '飞升抽卡权重加成'}, 'ja': {'pageTitle': 'Stellaris v4.6.1 全テックツリー＆アセンション図鑑（バニラ自動解析）', 'bootTitle': 'Stellaris テックツリー＆アセンション図鑑', 'bootSub': 'バニラ技術トポロジーと言語パックを初期化中', 'bootLoad': '言語パックを読み込み中...', 'bootIndex': '依存関係とローカライズ索引を構築中...', 'bootLayout': 'テックツリーをレイアウト中...', 'bootEdges': '前提ラインと表示位置を調整中...', 'bootDone': '準備完了', 'bootFallbackDone': '初期化完了', 'navPortal': '← ポータル', 'navTech': '★ Stellaris テックツリー', 'navSubtitle': 'バニラスクリプト自動解析 · オフライン対応', 'brandTitle': 'Stellaris v4.6.1 · テックツリー＆アセンション', 'tabEng': '⚙️ 工学', 'tabPhy': '⚛️ 物理学', 'tabSoc': '🧬 社会学', 'tabAsc': '⭐ アセンションパーク', 'focusOnlyOn': '🌐 全体ツリーに戻る', 'focusOnlyOff': '🎯 系統サブグラフに絞る', 'searchPlaceholder': '検索 ({n} 技術 / パーク / 効果 / ID)...', 'searchNoMatch': '現在のフィルタに一致する項目がありません', 'clearSel': '選択解除', 'legendOrtho': '主前提ライン', 'legendGlow': 'ホバー / 選択ハイライト', 'legendOr': 'OR 前提 (破線)', 'legendCross': '他分野連携', 'legendApBoost': 'AP 出現重み増加', 'legendRare': 'レア技術', 'legendDangerous': '危険技術', 'centerSel': '選択へ移動', 'fitScreen': '全体表示', 'closeBtn': '✕ 閉じる', 'jsonTitlePrefix': 'バニラスクリプト解析 JSON: ', 'footerDisclaimer': '非公式ファンツール · Stellaris のデータ・アイコン著作権は Paradox Interactive AB に帰属します', 'metaSub': '{ver} · {tech} 技術 / {ap} アセンション / {bld} 建造物 / {edge} 接続', 'areaZoneSuffix': ' 分野', 'allCount': 'すべて ({n})', 'empireMode': '帝国形態', 'empSettled': '🏛️ 定住', 'empNomadic': '🚀 遊牧', 'empAll': 'すべて', 'shipLabel': '艦船', 'shipAll': '全艦種', 'shipMech': '機械艦', 'shipBio': '生体艦', 'quickJump': 'クイック移動', 'badgeNomadCompact': '🚀遊牧', 'badgeNomadFull': '🚀 遊牧帝国専用', 'badgeNomadTitle': '遊牧帝国のみ研究可能', 'badgeSettledCompact': '🏛️定住', 'badgeSettledFull': '🏛️ 定住帝国専用', 'badgeSettledTitle': '定住帝国のみ研究可能', 'badgeBioCompact': '🧬生体', 'badgeBioFull': '🧬 生体艦専用', 'badgeBioTitle': '生体艦体系の帝国のみ利用可能', 'badgeMechCompact': '⚙️機械', 'badgeMechFull': '⚙️ 機械艦専用', 'badgeMechTitle': '機械艦体系の帝国のみ利用可能', 'pillHover': 'プレビュー', 'pillSelected': '選択中', 'pillApBoost': 'AP 加算', 'pillOr': 'OR 選択', 'pillCrossOut': '他分野アンロック', 'pillDown': '派生技術', 'pillCrossIn': '他分野前提', 'pillAndIn': 'AND 前提', 'jumpToTitle': '「{name}」へスムーズ移動', 'backPillPrefix': '← 戻る: ', 'backPillTitle': '「{name}」へ戻る', 'crossJumpLeft': '← {area}へ', 'crossJumpRight': '{area}へ →', 'crossJumpTitle': '{area}に切り替えて「{name}」を表示', 'returnBtnTitle': '前の視点に戻る', 'returnPrefix': '↩ 戻る: ', 'returnClearTitle': '戻り履歴をクリア', 'zoneCrossInBadge': '前提', 'zoneCrossInTitle': '他分野の前提技術', 'zoneTierTitle': 'ティア T{t}', 'zoneCrossOutBadge': '派生', 'zoneCrossOutTitle': '他分野の派生技術', 'countItems': '{n} 件', 'countTechs': '{n} 技術', 'subCols': '{n} 列', 'isolatedBadge': '独立', 'isolatedTitle': '独立技術 · 前提・派生なし (T0→T5 整列 · 分野別)', 'levelMain': 'レベル L{r} (ティア T{r})', 'levelDeep': 'レベル L{r} (拡張)', 'cardUnlockBld': '🏛️ {name} を解放', 'cardUnlockBldMore': ' 他{n}件', 'cardUnlockItem': '{type}を解放：{name}', 'cardUnlockItemMore': ' 他{n}件', 'cardFallbackDesc': 'クリックして解放項目と条件を表示', 'tagDangerous': '危険', 'tagRare': 'レア', 'tagRareFull': 'レア技術', 'tagDangerousFull': '危険技術', 'tagReqAp': '要 AP ≥{n}', 'costAsc': 'アセンション', 'costStart': '初期', 'drawerFocusOn': '🌐 全体ツリーに戻る', 'drawerFocusOff': '🎯 この技術の系統のみ表示', 'drawerSwitchArea': '↗ 「{label}」{kind}へ切替', 'drawerSwitchView': 'ビュー', 'drawerSwitchDisc': '分野', 'secEffects': '✨ 研究効果・補正（バニラ解析）', 'secEffectsFallback': '主に艦船モジュール、巨大構造物、決議、または派生技術の前提として機能します（下記参照）。', 'secUnlocks': '🔓 解放される建造物・モジュール・区画・巨大構造物', 'upkeepLabel': '維持費', 'typeBuilding': '建造物', 'typeUnlock': '解放', 'kpiCost': '研究コスト', 'kpiBaseWeight': '基本重み', 'kpiSimWeight': '計算重み', 'secPrereq': '前提条件（AND + OR）', 'noAndPrereq': '直接の AND 前提なし', 'orGroupTitle': '◇ OR グループ #{i}（いずれか1つ）', 'locate': '移動', 'locateTitle': '「{name}」へ移動', 'secEligibility': '出現資格と制限条件', 'zLockCount': '{n} 件の無効化条件', 'condSpawn': '• 出現条件', 'condNoLimit': '• 特別な帝国・起源制限なし（通常帝国で出現可能）', 'condPossible': '• 有効化条件', 'condZeroLock': '🚫 出現不可（重み ×0）', 'rawCondSummary': 'バニラスクリプトの生の条件を表示（上級）', 'secWeightMods': '出現重み補正（チェックでリアルタイム計算）', 'mutexTitle': '対立する志向軸やゲシュタルト意識は排他選択されます', 'mutexPrefix': '排他 · ', 'secDownstream': '直接の派生技術・パーク ({n})', 'downstreamSub': '派生技術 / パーク', 'noDownstream': '派生する下位ノードはありません', 'edgeAnd': 'AND 必須前提', 'edgeOr': 'OR 選択前提（いずれか1つ）', 'edgeApPot': 'アセンション必須解放', 'edgeApBoost': 'アセンション出現重み加算'}, 'ko': {'pageTitle': 'Stellaris v4.6.1 전체 기술 트리 및 승천 특전 도감 (바닐라 자동 분석)', 'bootTitle': 'Stellaris 기술 트리 & 승천 도감', 'bootSub': '바닐라 기술 구조 및 언어 팩 초기화 중', 'bootLoad': '언어 팩 불러오는 중...', 'bootIndex': '의존성 및 번역 색인 생성 중...', 'bootLayout': '기술 트리 레이아웃 계산 중...', 'bootEdges': '선행 연결선 렌더링 중...', 'bootDone': '준비 완료', 'bootFallbackDone': '초기화 완료', 'navPortal': '← 포털', 'navTech': '★ Stellaris 기술 트리', 'navSubtitle': '바닐라 스크립트 자동 분석 · 오프라인 지원', 'brandTitle': 'Stellaris v4.6.1 · 기술 트리 & 승천 특전', 'tabEng': '⚙️ 공학', 'tabPhy': '⚛️ 물리학', 'tabSoc': '🧬 사회학', 'tabAsc': '⭐ 승천 특전', 'focusOnlyOn': '🌐 전체 트리로 돌아가기', 'focusOnlyOff': '🎯 계통 하위 그래프 집중', 'searchPlaceholder': '검색 ({n}개 기술 / 승천 / 효과 / ID)...', 'searchNoMatch': '현재 필터와 일치하는 항목이 없습니다', 'clearSel': '선택 해제', 'legendOrtho': '기본 선행선', 'legendGlow': '호버 / 선택 강조', 'legendOr': 'OR 선행 (점선)', 'legendCross': '타 분야 연계', 'legendApBoost': '승천 가중치 증가', 'legendRare': '희귀 기술', 'legendDangerous': '위험 기술', 'centerSel': '선택 이동', 'fitScreen': '화면에 맞추기', 'closeBtn': '✕ 닫기', 'jsonTitlePrefix': '바닐라 스크립트 분석 JSON: ', 'footerDisclaimer': '비공식 팬 도구 · Stellaris 데이터 및 아이콘 저작권은 Paradox Interactive AB에 있습니다', 'metaSub': '{ver} · 기술 {tech} / 승천 {ap} / 건물 {bld} / 연결 {edge}', 'areaZoneSuffix': ' 세부 분야', 'allCount': '전체 ({n})', 'empireMode': '제국 유형', 'empSettled': '🏛️ 정착', 'empNomadic': '🚀 유목', 'empAll': '전체', 'shipLabel': '함선', 'shipAll': '모든 함선', 'shipMech': '기계 함선', 'shipBio': '생체 함선', 'quickJump': '빠른 이동', 'badgeNomadCompact': '🚀유목', 'badgeNomadFull': '🚀 유목 제국 전용', 'badgeNomadTitle': '유목 제국만 연구 가능', 'badgeSettledCompact': '🏛️정착', 'badgeSettledFull': '🏛️ 정착 제국 전용', 'badgeSettledTitle': '정착 제국만 연구 가능', 'badgeBioCompact': '🧬생체', 'badgeBioFull': '🧬 생체 함선 전용', 'badgeBioTitle': '생체 함선 제국만 사용 가능', 'badgeMechCompact': '⚙️기계', 'badgeMechFull': '⚙️ 기계 함선 전용', 'badgeMechTitle': '기계 함선 제국만 사용 가능', 'pillHover': '미리보기', 'pillSelected': '선택됨', 'pillApBoost': '승천 가중치', 'pillOr': 'OR 선택', 'pillCrossOut': '타 분야 해금', 'pillDown': '후속 기술', 'pillCrossIn': '타 분야 선행', 'pillAndIn': 'AND 선행', 'jumpToTitle': '"{name}"(으)로 이동', 'backPillPrefix': '← 이전: ', 'backPillTitle': '"{name}"(으)로 돌아가기', 'crossJumpLeft': '← {area} 이동', 'crossJumpRight': '{area} 이동 →', 'crossJumpTitle': '{area} 분야로 전환하여 "{name}" 보기', 'returnBtnTitle': '이전 화면으로 돌아가기', 'returnPrefix': '↩ 돌아가기: ', 'returnClearTitle': '이동 기록 지우기', 'zoneCrossInBadge': '선행', 'zoneCrossInTitle': '타 분야 선행 기술', 'zoneTierTitle': '티어 T{t}', 'zoneCrossOutBadge': '후속', 'zoneCrossOutTitle': '타 분야 후속 해금', 'countItems': '{n}개', 'countTechs': '기술 {n}개', 'subCols': '{n}열', 'isolatedBadge': '독립', 'isolatedTitle': '독립 기술 · 선행/후속 없음 (T0→T5 정렬 · 분야별)', 'levelMain': '레벨 L{r} (티어 T{r})', 'levelDeep': '레벨 L{r} (확장)', 'cardUnlockBld': '🏛️ {name} 해금', 'cardUnlockBldMore': ' 외 {n}개', 'cardUnlockItem': '{type} 해금: {name}', 'cardUnlockItemMore': ' 외 {n}개', 'cardFallbackDesc': '클릭하여 해금 항목 및 조건 확인', 'tagDangerous': '위험', 'tagRare': '희귀', 'tagRareFull': '희귀 기술', 'tagDangerousFull': '위험 기술', 'tagReqAp': '승천 ≥{n} 필요', 'costAsc': '승천', 'costStart': '시작', 'drawerFocusOn': '🌐 전체 트리로 돌아가기', 'drawerFocusOff': '🎯 이 노드의 계통만 보기', 'drawerSwitchArea': '↗ {label} {kind}(으)로 전환', 'drawerSwitchView': '보기', 'drawerSwitchDisc': '분야', 'secEffects': '✨ 연구 효과 및 수정치 (바닐라 분석)', 'secEffectsFallback': '주로 함선 부품, 거대 구조물, 결의안 또는 후속 기술의 선행 조건으로 사용됩니다(아래 참조).', 'secUnlocks': '🔓 해금 건물 / 부품 / 지구 / 거대 구조물', 'upkeepLabel': '유지비', 'typeBuilding': '건물', 'typeUnlock': '해금', 'kpiCost': '연구 비용', 'kpiBaseWeight': '기본 가중치', 'kpiSimWeight': '계산 가중치', 'secPrereq': '선행 조건 (AND + OR)', 'noAndPrereq': '직접 AND 선행 조건 없음', 'orGroupTitle': '◇ OR 그룹 #{i} (하나 이상)', 'locate': '이동', 'locateTitle': '"{name}"(으)로 이동', 'secEligibility': '등장 자격 및 제한 조건', 'zLockCount': '비활성 규칙 {n}개', 'condSpawn': '• 등장 요구 조건', 'condNoLimit': '• 특수 제국/기원 제한 없음 (일반 제국 등장 가능)', 'condPossible': '• 활성화 요구 조건', 'condZeroLock': '🚫 등장 불가 (가중치 ×0)', 'rawCondSummary': '바닐라 스크립트 원본 조건 보기 (고급)', 'secWeightMods': '등장 가중치 수정치 (체크하여 실시간 계산)', 'mutexTitle': '상반된 윤리관 축 또는 게슈탈트 의식은 상호 배타적입니다', 'mutexPrefix': '상호 배타 · ', 'secDownstream': '직접 후속 해금 ({n})', 'downstreamSub': '후속 기술 / 승천', 'noDownstream': '후속 의존 노드가 없습니다', 'edgeAnd': 'AND 필수 선행', 'edgeOr': 'OR 선택 선행 (하나 이상)', 'edgeApPot': '승천 특전 필수 해금', 'edgeApBoost': '승천 특전 가중치 증가'}, 'ru': {'pageTitle': 'Stellaris v4.6.1 — Полное дерево технологий и вознесения', 'bootTitle': 'Дерево технологий и вознесения Stellaris', 'bootSub': 'Инициализация графа технологий и языкового пакета', 'bootLoad': 'Загрузка языкового пакета...', 'bootIndex': 'Построение индексов зависимостей...', 'bootLayout': 'Расчёт раскладки дерева технологий...', 'bootEdges': 'Отрисовка связей и подгонка экрана...', 'bootDone': 'Готово', 'bootFallbackDone': 'Инициализировано', 'navPortal': '← Портал', 'navTech': '★ Дерево технологий Stellaris', 'navSubtitle': 'Авторазбор скриптов игры · Работает офлайн', 'brandTitle': 'Stellaris v4.6.1 · Дерево технологий и вознесения', 'tabEng': '⚙️ Инженерия', 'tabPhy': '⚛️ Физика', 'tabSoc': '🧬 Социология', 'tabAsc': '⭐ Бонусы вознесения', 'focusOnlyOn': '🌐 Вернуться к полному дереву', 'focusOnlyOff': '🎯 Показать только ветку узла', 'searchPlaceholder': 'Поиск ({n} техн. / бонусов / эффектов / ID)...', 'searchNoMatch': 'Нет совпадений по текущим фильтрам', 'clearSel': 'Сбросить', 'legendOrtho': 'Основная связь', 'legendGlow': 'Наведение / выбор', 'legendOr': 'Условие ИЛИ (пунктир)', 'legendCross': 'Междисциплинарная', 'legendApBoost': 'Бонус веса от вознесения', 'legendRare': 'Редкая технология', 'legendDangerous': 'Опасная технология', 'centerSel': 'К выбранному', 'fitScreen': 'Вместить', 'closeBtn': '✕ Закрыть', 'jsonTitlePrefix': 'Исходный JSON скрипта: ', 'footerDisclaimer': 'Неофициальный инструмент · Данные и иконки Stellaris принадлежат Paradox Interactive AB', 'metaSub': '{ver} · {tech} техн. / {ap} вознесений / {bld} сооружений / {edge} связей', 'areaZoneSuffix': ' — категории', 'allCount': 'Все ({n})', 'empireMode': 'Империя', 'empSettled': '🏛️ Оседлая', 'empNomadic': '🚀 Кочевая', 'empAll': 'Все', 'shipLabel': 'Корабли', 'shipAll': 'Все корабли', 'shipMech': 'Механические', 'shipBio': 'Биокорабли', 'quickJump': 'Быстрый переход', 'badgeNomadCompact': '🚀Кочев.', 'badgeNomadFull': '🚀 Только кочевники', 'badgeNomadTitle': 'Доступно только кочевым империям', 'badgeSettledCompact': '🏛️Оседл.', 'badgeSettledFull': '🏛️ Только оседлые', 'badgeSettledTitle': 'Доступно только оседлым империям', 'badgeBioCompact': '🧬Био', 'badgeBioFull': '🧬 Только биокорабли', 'badgeBioTitle': 'Доступно только империям с биокораблями', 'badgeMechCompact': '⚙️Мех.', 'badgeMechFull': '⚙️ Только мех. корабли', 'badgeMechTitle': 'Доступно только империям с механическими кораблями', 'pillHover': 'Просмотр', 'pillSelected': 'Выбрано', 'pillApBoost': 'Бонус вознес.', 'pillOr': 'Выбор ИЛИ', 'pillCrossOut': 'Открывает в др. ветке', 'pillDown': 'Открывает далее', 'pillCrossIn': 'Треб. из др. ветки', 'pillAndIn': 'Требование И', 'jumpToTitle': 'Перейти к «{name}»', 'backPillPrefix': '← Назад: ', 'backPillTitle': 'Вернуться к «{name}»', 'crossJumpLeft': '← В {area}', 'crossJumpRight': 'В {area} →', 'crossJumpTitle': 'Перейти в раздел «{area}» к «{name}»', 'returnBtnTitle': 'Вернуться к предыдущему виду', 'returnPrefix': '↩ Назад: ', 'returnClearTitle': 'Очистить историю переходов', 'zoneCrossInBadge': 'Треб.', 'zoneCrossInTitle': 'Междисциплинарные требования', 'zoneTierTitle': 'Уровень T{t}', 'zoneCrossOutBadge': 'Далее', 'zoneCrossOutTitle': 'Открывает в других областях', 'countItems': '{n} шт.', 'countTechs': '{n} техн.', 'subCols': '{n} кол.', 'isolatedBadge': 'Отдельные', 'isolatedTitle': 'Отдельные технологии · без требований и продолжений (T0→T5)', 'levelMain': 'Уровень L{r} (Тир T{r})', 'levelDeep': 'Уровень L{r} (углубл.)', 'cardUnlockBld': '🏛️ Открывает: {name}', 'cardUnlockBldMore': ' и ещё {n}', 'cardUnlockItem': 'Открывает ({type}): {name}', 'cardUnlockItemMore': ' и ещё {n}', 'cardFallbackDesc': 'Нажмите для просмотра открытий и условий', 'tagDangerous': 'Опасная', 'tagRare': 'Редкая', 'tagRareFull': 'Редкая технология', 'tagDangerousFull': 'Опасная технология', 'tagReqAp': 'Нужно ≥{n} возн.', 'costAsc': 'Вознес.', 'costStart': 'Старт', 'drawerFocusOn': '🌐 Вернуться к полному дереву', 'drawerFocusOff': '🎯 Показать ветку этого узла', 'drawerSwitchArea': '↗ Перейти в «{label}» ({kind})', 'drawerSwitchView': 'раздел', 'drawerSwitchDisc': 'ветка', 'secEffects': '✨ Эффекты и модификаторы (из скриптов игры)', 'secEffectsFallback': 'Эта технология в основном открывает компоненты кораблей, мегасооружения, резолюции или следующие технологии (см. ниже).', 'secUnlocks': '🔓 Открываемые сооружения / компоненты / районы / мегасооружения', 'upkeepLabel': 'Содержание', 'typeBuilding': 'Сооружение', 'typeUnlock': 'Открытие', 'kpiCost': 'Стоимость', 'kpiBaseWeight': 'Базовый вес', 'kpiSimWeight': 'Итоговый вес', 'secPrereq': 'Требования (И + ИЛИ)', 'noAndPrereq': 'Нет прямых требований (И)', 'orGroupTitle': '◇ Группа ИЛИ #{i} (любое из)', 'locate': 'Найти', 'locateTitle': 'Перейти к «{name}»', 'secEligibility': 'Условия выпадения и ограничения', 'zLockCount': '{n} правил запрета', 'condSpawn': '• Условия появления', 'condNoLimit': '• Нет особых ограничений происхождения/империи', 'condPossible': '• Условия активации', 'condZeroLock': '🚫 Не может выпасть (вес ×0)', 'rawCondSummary': 'Показать исходные условия скрипта (продвинутое)', 'secWeightMods': 'Модификаторы веса (отметьте для расчёта)', 'mutexTitle': 'Противоположные этики и гештальт-сознание взаимоисключаются', 'mutexPrefix': 'Взаимоискл. · ', 'secDownstream': 'Прямые последующие открытия ({n})', 'downstreamSub': 'Следующая технология / вознесение', 'noDownstream': 'Нет зависимых последующих узлов', 'edgeAnd': 'Обязательное требование (И)', 'edgeOr': 'Альтернативное требование (ИЛИ)', 'edgeApPot': 'Обязательно для бонуса вознесения', 'edgeApBoost': 'Бонус веса от вознесения'}, 'de': {'pageTitle': 'Stellaris v4.6.1 — Interaktiver Technologiebaum & Aufstiegsvorteile', 'bootTitle': 'Stellaris Technologiebaum & Aufstiegsvorteile', 'bootSub': 'Initialisiere Technologiestruktur & Sprachpaket', 'bootLoad': 'Sprachpaket wird geladen...', 'bootIndex': 'Abhängigkeits- & Sprachindex wird erstellt...', 'bootLayout': 'Technologiebaum wird angeordnet...', 'bootEdges': 'Verbindungen werden gerendert...', 'bootDone': 'Bereit', 'bootFallbackDone': 'Initialisiert', 'navPortal': '← Portal', 'navTech': '★ Stellaris Technologiebaum', 'navSubtitle': 'Automatisch aus Spielskripten · Offline nutzbar', 'brandTitle': 'Stellaris v4.6.1 · Technologiebaum & Aufstieg', 'tabEng': '⚙️ Ingenieurwesen', 'tabPhy': '⚛️ Physik', 'tabSoc': '🧬 Sozialforschung', 'tabAsc': '⭐ Aufstiegsvorteile', 'focusOnlyOn': '🌐 Zurück zum Gesamtbaum', 'focusOnlyOff': '🎯 Nur diesen Zweig fokussieren', 'searchPlaceholder': 'Suchen ({n} Techs / Vorteile / Effekte / ID)...', 'searchNoMatch': 'Keine Treffer unter den aktuellen Filtern', 'clearSel': 'Auswahl aufheben', 'legendOrtho': 'Hauptverbindung', 'legendGlow': 'Hover / Aktiv', 'legendOr': 'ODER-Voraussetzung', 'legendCross': 'Fachübergreifend', 'legendApBoost': 'Aufstiegs-Gewichtsbonus', 'legendRare': 'Seltene Tech', 'legendDangerous': 'Gefährliche Tech', 'centerSel': 'Zentrieren', 'fitScreen': 'Anpassen', 'closeBtn': '✕ Schließen', 'jsonTitlePrefix': 'Extrahiertes Skript-JSON: ', 'footerDisclaimer': 'Inoffizielles Fan-Tool · Stellaris-Daten & Icons © Paradox Interactive AB', 'metaSub': '{ver} · {tech} Techs / {ap} Aufstiegsvorteile / {bld} Gebäude / {edge} Verbindungen', 'areaZoneSuffix': ' Kategorien', 'allCount': 'Alle ({n})', 'empireMode': 'Reich', 'empSettled': '🏛️ Sesshaft', 'empNomadic': '🚀 Nomadisch', 'empAll': 'Alle', 'shipLabel': 'Schiffe', 'shipAll': 'Alle Schiffe', 'shipMech': 'Mechanisch', 'shipBio': 'Bio-Schiffe', 'quickJump': 'Schnellsprung', 'badgeNomadCompact': '🚀Nomad.', 'badgeNomadFull': '🚀 Nur Nomadisch', 'badgeNomadTitle': 'Nur für nomadische Reiche verfügbar', 'badgeSettledCompact': '🏛️Sessh.', 'badgeSettledFull': '🏛️ Nur Sesshaft', 'badgeSettledTitle': 'Nur für sesshafte Reiche verfügbar', 'badgeBioCompact': '🧬Bio', 'badgeBioFull': '🧬 Nur Bio-Schiffe', 'badgeBioTitle': 'Nur für Reiche mit Bio-Schiffen verfügbar', 'badgeMechCompact': '⚙️Mech.', 'badgeMechFull': '⚙️ Nur Mech.-Schiffe', 'badgeMechTitle': 'Nur für Reiche mit mechanischen Schiffen verfügbar', 'pillHover': 'Vorschau', 'pillSelected': 'Ausgewählt', 'pillApBoost': 'Aufstiegs-Bonus', 'pillOr': 'ODER-Wahl', 'pillCrossOut': 'Fachübergreifend frei', 'pillDown': 'Folgetech', 'pillCrossIn': 'Fachübergreifend Voraus.', 'pillAndIn': 'UND-Voraussetzung', 'jumpToTitle': 'Zu „{name}“ springen', 'backPillPrefix': '← Zurück: ', 'backPillTitle': 'Zurück zu „{name}“', 'crossJumpLeft': '← Zu {area}', 'crossJumpRight': 'Zu {area} →', 'crossJumpTitle': 'Zu {area} wechseln und „{name}“ zentrieren', 'returnBtnTitle': 'Zur vorherigen Ansicht zurückkehren', 'returnPrefix': '↩ Zurück: ', 'returnClearTitle': 'Verlauf leeren', 'zoneCrossInBadge': 'Voraus.', 'zoneCrossInTitle': 'Fachübergreifende Voraussetzungen', 'zoneTierTitle': 'Stufe T{t}', 'zoneCrossOutBadge': 'Folge', 'zoneCrossOutTitle': 'Fachübergreifende Freischaltungen', 'countItems': '{n} Einträge', 'countTechs': '{n} Techs', 'subCols': '{n} Spalten', 'isolatedBadge': 'Isoliert', 'isolatedTitle': 'Isolierte Technologien · Ohne Voraussetzungen oder Folgetechs (T0→T5)', 'levelMain': 'Ebene L{r} (Stufe T{r})', 'levelDeep': 'Ebene L{r} (Vertieft)', 'cardUnlockBld': '🏛️ Schaltet frei: {name}', 'cardUnlockBldMore': ' +{n} weitere', 'cardUnlockItem': 'Schaltet {type} frei: {name}', 'cardUnlockItemMore': ' +{n} weitere', 'cardFallbackDesc': 'Klicken für Freischaltungen & Bedingungen', 'tagDangerous': 'Gefährlich', 'tagRare': 'Selten', 'tagRareFull': 'Seltene Technologie', 'tagDangerousFull': 'Gefährliche Technologie', 'tagReqAp': 'Benötigt ≥{n} APs', 'costAsc': 'Aufstieg', 'costStart': 'Start', 'drawerFocusOn': '🌐 Zurück zum Gesamtbaum', 'drawerFocusOff': '🎯 Nur Zweig dieses Knotens anzeigen', 'drawerSwitchArea': '↗ Zu {label} ({kind}) wechseln', 'drawerSwitchView': 'Ansicht', 'drawerSwitchDisc': 'Baum', 'secEffects': '✨ Effekte & Modifikatoren (aus Spielskripten)', 'secEffectsFallback': 'Diese Technologie schaltet primär Schiffskomponenten, Megastrukturen, Resolutionen oder Folgetechs frei (siehe unten).', 'secUnlocks': '🔓 Freigeschaltete Gebäude / Komponenten / Distrikte / Megastrukturen', 'upkeepLabel': 'Unterhalt', 'typeBuilding': 'Gebäude', 'typeUnlock': 'Freischaltung', 'kpiCost': 'Forschungskosten', 'kpiBaseWeight': 'Basisgewicht', 'kpiSimWeight': 'Sim.-Gewicht', 'secPrereq': 'Voraussetzungen (UND + ODER)', 'noAndPrereq': 'Keine direkten UND-Voraussetzungen', 'orGroupTitle': '◇ ODER-Gruppe #{i} (beliebige)', 'locate': 'Zeigen', 'locateTitle': 'Zu „{name}“ springen', 'secEligibility': 'Ziehungsbedingungen & Einschränkungen', 'zLockCount': '{n} Sperrregeln', 'condSpawn': '• Erscheinungsbedingungen', 'condNoLimit': '• Keine besonderen Reichs-/Ursprungsbeschränkungen', 'condPossible': '• Aktivierungsbedingungen', 'condZeroLock': '🚫 Nicht ziehbar (Gewicht ×0)', 'rawCondSummary': 'Rohbedingungen aus Spielskript anzeigen (Erweitert)', 'secWeightMods': 'Gewichtungsmodifikatoren (zum Simulieren anhaken)', 'mutexTitle': 'Gegensätzliche Ethiken & Gestaltbewusstsein schließen sich gegenseitig aus', 'mutexPrefix': 'Exklusiv · ', 'secDownstream': 'Direkte Folgefreischaltungen ({n})', 'downstreamSub': 'Folgetech / Aufstieg', 'noDownstream': 'Keine abhängigen Folgeknoten', 'edgeAnd': 'UND-Voraussetzung', 'edgeOr': 'ODER-Voraussetzung (eine davon)', 'edgeApPot': 'Aufstiegsvorteil-Freischaltung', 'edgeApBoost': 'Aufstiegs-Gewichtsbonus'}, 'fr': {'pageTitle': "Stellaris v4.6.1 — Arbre technologique & Atouts d'ascension", 'bootTitle': 'Arbre technologique & Ascension Stellaris', 'bootSub': 'Initialisation de la topologie et du pack de langue', 'bootLoad': 'Chargement du pack de langue...', 'bootIndex': 'Construction des index de dépendances...', 'bootLayout': "Calcul de la disposition de l'arbre...", 'bootEdges': 'Rendu des liens et ajustement de la vue...', 'bootDone': 'Prêt', 'bootFallbackDone': 'Initialisé', 'navPortal': '← Portail', 'navTech': '★ Arbre technologique Stellaris', 'navSubtitle': 'Analysé depuis les scripts du jeu · Hors ligne', 'brandTitle': 'Stellaris v4.6.1 · Arbre technologique & Ascension', 'tabEng': '⚙️ Ingénierie', 'tabPhy': '⚛️ Physique', 'tabSoc': '🧬 Société', 'tabAsc': "⭐ Atouts d'ascension", 'focusOnlyOn': "🌐 Retour à l'arbre complet", 'focusOnlyOff': '🎯 Cibler la lignée', 'searchPlaceholder': 'Rechercher ({n} techs / atouts / effets / ID)...', 'searchNoMatch': 'Aucun élément correspondant aux filtres', 'clearSel': 'Effacer', 'legendOrtho': 'Lien principal', 'legendGlow': 'Survol / Actif', 'legendOr': 'Prérequis OU (pointillé)', 'legendCross': 'Inter-disciplines', 'legendApBoost': 'Bonus poids Ascension', 'legendRare': 'Tech rare', 'legendDangerous': 'Tech dangereuse', 'centerSel': 'Centrer', 'fitScreen': 'Ajuster', 'closeBtn': '✕ Fermer', 'jsonTitlePrefix': 'JSON extrait du script : ', 'footerDisclaimer': 'Outil communautaire non officiel · Données et icônes Stellaris © Paradox Interactive AB', 'metaSub': '{ver} · {tech} Techs / {ap} Atouts / {bld} Bâtiments / {edge} Liens', 'areaZoneSuffix': ' — Catégories', 'allCount': 'Tout ({n})', 'empireMode': 'Empire', 'empSettled': '🏛️ Sédentaire', 'empNomadic': '🚀 Nomade', 'empAll': 'Tous', 'shipLabel': 'Vaisseaux', 'shipAll': 'Tous', 'shipMech': 'Mécaniques', 'shipBio': 'Bio-vaisseaux', 'quickJump': 'Accès rapide', 'badgeNomadCompact': '🚀Nomade', 'badgeNomadFull': '🚀 Nomades uniquement', 'badgeNomadTitle': 'Disponible uniquement pour les empires nomades', 'badgeSettledCompact': '🏛️Sédent.', 'badgeSettledFull': '🏛️ Sédentaires uniquement', 'badgeSettledTitle': 'Disponible uniquement pour les empires sédentaires', 'badgeBioCompact': '🧬Bio', 'badgeBioFull': '🧬 Bio-vaisseaux uniquement', 'badgeBioTitle': 'Disponible uniquement pour les empires à bio-vaisseaux', 'badgeMechCompact': '⚙️Méca', 'badgeMechFull': '⚙️ Vaisseaux méca uniquement', 'badgeMechTitle': 'Disponible uniquement pour les empires à vaisseaux mécaniques', 'pillHover': 'Aperçu', 'pillSelected': 'Sélectionné', 'pillApBoost': 'Bonus Ascension', 'pillOr': 'Choix OU', 'pillCrossOut': 'Débloque (autre domaine)', 'pillDown': 'Suite', 'pillCrossIn': 'Prérequis (autre domaine)', 'pillAndIn': 'Prérequis ET', 'jumpToTitle': 'Aller vers « {name} »', 'backPillPrefix': '← Retour : ', 'backPillTitle': 'Revenir à « {name} »', 'crossJumpLeft': '← Vers {area}', 'crossJumpRight': 'Vers {area} →', 'crossJumpTitle': 'Passer à {area} et centrer sur « {name} »', 'returnBtnTitle': 'Revenir à la vue précédente', 'returnPrefix': '↩ Retour : ', 'returnClearTitle': "Effacer l'historique", 'zoneCrossInBadge': 'Préreq.', 'zoneCrossInTitle': 'Prérequis inter-disciplines', 'zoneTierTitle': 'Palier T{t}', 'zoneCrossOutBadge': 'Suite', 'zoneCrossOutTitle': 'Déblocages inter-disciplines', 'countItems': '{n} éléments', 'countTechs': '{n} techs', 'subCols': '{n} col.', 'isolatedBadge': 'Isolées', 'isolatedTitle': 'Technologies isolées · Sans prérequis ni suite (T0→T5)', 'levelMain': 'Niveau L{r} (Palier T{r})', 'levelDeep': 'Niveau L{r} (Approfondi)', 'cardUnlockBld': '🏛️ Débloque {name}', 'cardUnlockBldMore': ' +{n} autres', 'cardUnlockItem': 'Débloque ({type}) : {name}', 'cardUnlockItemMore': ' +{n} autres', 'cardFallbackDesc': 'Cliquer pour voir les déblocages et conditions', 'tagDangerous': 'Dangereuse', 'tagRare': 'Rare', 'tagRareFull': 'Technologie rare', 'tagDangerousFull': 'Technologie dangereuse', 'tagReqAp': 'Req. ≥{n} atouts', 'costAsc': 'Atout', 'costStart': 'Départ', 'drawerFocusOn': "🌐 Retour à l'arbre complet", 'drawerFocusOff': '🎯 Cibler la lignée de ce nœud', 'drawerSwitchArea': '↗ Passer à {label} ({kind})', 'drawerSwitchView': 'Vue', 'drawerSwitchDisc': 'Arbre', 'secEffects': '✨ Effets & Modificateurs (scripts du jeu)', 'secEffectsFallback': 'Cette technologie débloque principalement des composants, mégastructures, résolutions ou technologies suivantes (voir ci-dessous).', 'secUnlocks': '🔓 Bâtiments / Composants / Districts / Mégastructures débloqués', 'upkeepLabel': 'Entretien', 'typeBuilding': 'Bâtiment', 'typeUnlock': 'Déblocage', 'kpiCost': 'Coût de recherche', 'kpiBaseWeight': 'Poids de base', 'kpiSimWeight': 'Poids simulé', 'secPrereq': 'Prérequis (ET + OU)', 'noAndPrereq': 'Aucun prérequis ET direct', 'orGroupTitle': '◇ Groupe OU #{i} (au moins un)', 'locate': 'Localiser', 'locateTitle': 'Centrer sur « {name} »', 'secEligibility': 'Conditions de tirage & Restrictions', 'zLockCount': "{n} règles d'exclusion", 'condSpawn': "• Conditions d'apparition", 'condNoLimit': "• Aucune restriction d'empire ou d'origine particulière", 'condPossible': "• Conditions d'activation", 'condZeroLock': '🚫 Impossible à tirer (Poids ×0)', 'rawCondSummary': 'Voir les conditions brutes du script (Avancé)', 'secWeightMods': 'Modificateurs de poids (cocher pour simuler)', 'mutexTitle': "Les axes d'éthique opposés et la Conscience Gestalt s'excluent mutuellement", 'mutexPrefix': 'Exclusif · ', 'secDownstream': 'Déblocages directs suivants ({n})', 'downstreamSub': 'Tech / Atout suivant', 'noDownstream': 'Aucun nœud dépendant en aval', 'edgeAnd': 'Prérequis ET', 'edgeOr': 'Prérequis OU (au choix)', 'edgeApPot': 'Déblocage requis par Atout', 'edgeApBoost': 'Bonus de poids par Atout'}, 'es': {'pageTitle': 'Stellaris v4.6.1 — Árbol tecnológico y ventajas de ascensión', 'bootTitle': 'Árbol tecnológico y ascensión de Stellaris', 'bootSub': 'Inicializando topología y paquete de idioma', 'bootLoad': 'Cargando paquete de idioma...', 'bootIndex': 'Construyendo índices de dependencias...', 'bootLayout': 'Calculando diseño del árbol tecnológico...', 'bootEdges': 'Renderizando conexiones y ajustando vista...', 'bootDone': 'Listo', 'bootFallbackDone': 'Inicializado', 'navPortal': '← Portal', 'navTech': '★ Árbol tecnológico de Stellaris', 'navSubtitle': 'Extraído de scripts del juego · Compatible sin conexión', 'brandTitle': 'Stellaris v4.6.1 · Árbol tecnológico y ascensión', 'tabEng': '⚙️ Ingeniería', 'tabPhy': '⚛️ Física', 'tabSoc': '🧬 Sociedad', 'tabAsc': '⭐ Ventajas de ascensión', 'focusOnlyOn': '🌐 Volver al árbol completo', 'focusOnlyOff': '🎯 Enfocar linaje del nodo', 'searchPlaceholder': 'Buscar ({n} tecn. / ventajas / efectos / ID)...', 'searchNoMatch': 'No hay coincidencias con los filtros actuales', 'clearSel': 'Limpiar', 'legendOrtho': 'Conexión principal', 'legendGlow': 'Resaltado / Activo', 'legendOr': 'Requisito O (discontinuo)', 'legendCross': 'Interdisciplinar', 'legendApBoost': 'Bono de peso por Ascensión', 'legendRare': 'Tecn. rara', 'legendDangerous': 'Tecn. peligrosa', 'centerSel': 'Centrar', 'fitScreen': 'Ajustar', 'closeBtn': '✕ Cerrar', 'jsonTitlePrefix': 'JSON extraído del script: ', 'footerDisclaimer': 'Herramienta no oficial · Datos e iconos de Stellaris © Paradox Interactive AB', 'metaSub': '{ver} · {tech} Tecn. / {ap} Ventajas / {bld} Edificios / {edge} Enlaces', 'areaZoneSuffix': ' — Categorías', 'allCount': 'Todas ({n})', 'empireMode': 'Imperio', 'empSettled': '🏛️ Sedentario', 'empNomadic': '🚀 Nómada', 'empAll': 'Todos', 'shipLabel': 'Naves', 'shipAll': 'Todas', 'shipMech': 'Mecánicas', 'shipBio': 'Bionaves', 'quickJump': 'Salto rápido', 'badgeNomadCompact': '🚀Nómada', 'badgeNomadFull': '🚀 Solo nómadas', 'badgeNomadTitle': 'Disponible solo para imperios nómadas', 'badgeSettledCompact': '🏛️Sedent.', 'badgeSettledFull': '🏛️ Solo sedentarios', 'badgeSettledTitle': 'Disponible solo para imperios sedentarios', 'badgeBioCompact': '🧬Bio', 'badgeBioFull': '🧬 Solo bionaves', 'badgeBioTitle': 'Disponible solo para imperios con bionaves', 'badgeMechCompact': '⚙️Mec.', 'badgeMechFull': '⚙️ Solo naves mecánicas', 'badgeMechTitle': 'Disponible solo para imperios con naves mecánicas', 'pillHover': 'Vista previa', 'pillSelected': 'Seleccionado', 'pillApBoost': 'Bono Ascensión', 'pillOr': 'Opción O', 'pillCrossOut': 'Desbloqueo en otra rama', 'pillDown': 'Siguiente', 'pillCrossIn': 'Requisito de otra rama', 'pillAndIn': 'Requisito Y', 'jumpToTitle': 'Ir a «{name}»', 'backPillPrefix': '← Volver: ', 'backPillTitle': 'Volver a «{name}»', 'crossJumpLeft': '← Ir a {area}', 'crossJumpRight': 'Ir a {area} →', 'crossJumpTitle': 'Cambiar a {area} y centrar en «{name}»', 'returnBtnTitle': 'Volver a la vista anterior', 'returnPrefix': '↩ Volver: ', 'returnClearTitle': 'Limpiar historial', 'zoneCrossInBadge': 'Req.', 'zoneCrossInTitle': 'Requisitos interdisciplinares', 'zoneTierTitle': 'Nivel T{t}', 'zoneCrossOutBadge': 'Sig.', 'zoneCrossOutTitle': 'Desbloqueos interdisciplinares', 'countItems': '{n} elementos', 'countTechs': '{n} tecn.', 'subCols': '{n} col.', 'isolatedBadge': 'Aisladas', 'isolatedTitle': 'Tecnologías aisladas · Sin requisitos ni continuación (T0→T5)', 'levelMain': 'Nivel L{r} (Tier T{r})', 'levelDeep': 'Nivel L{r} (Profundizado)', 'cardUnlockBld': '🏛️ Desbloquea {name}', 'cardUnlockBldMore': ' +{n} más', 'cardUnlockItem': 'Desbloquea ({type}): {name}', 'cardUnlockItemMore': ' +{n} más', 'cardFallbackDesc': 'Haz clic para ver desbloqueos y condiciones', 'tagDangerous': 'Peligrosa', 'tagRare': 'Rara', 'tagRareFull': 'Tecnología rara', 'tagDangerousFull': 'Tecnología peligrosa', 'tagReqAp': 'Req. ≥{n} ventajas', 'costAsc': 'Ascensión', 'costStart': 'Inicial', 'drawerFocusOn': '🌐 Volver al árbol completo', 'drawerFocusOff': '🎯 Enfocar linaje de este nodo', 'drawerSwitchArea': '↗ Cambiar a {label} ({kind})', 'drawerSwitchView': 'Vista', 'drawerSwitchDisc': 'Árbol', 'secEffects': '✨ Efectos y modificadores (scripts del juego)', 'secEffectsFallback': 'Esta tecnología desbloquea principalmente componentes de naves, megaestructuras, resoluciones o tecnologías posteriores (ver abajo).', 'secUnlocks': '🔓 Edificios / Componentes / Distritos / Megaestructuras desbloqueados', 'upkeepLabel': 'Mantenimiento', 'typeBuilding': 'Edificio', 'typeUnlock': 'Desbloqueo', 'kpiCost': 'Coste de inv.', 'kpiBaseWeight': 'Peso base', 'kpiSimWeight': 'Peso sim.', 'secPrereq': 'Requisitos (Y + O)', 'noAndPrereq': 'Sin requisitos Y directos', 'orGroupTitle': '◇ Grupo O #{i} (cualquiera)', 'locate': 'Ubicar', 'locateTitle': 'Ir a «{name}»', 'secEligibility': 'Elegibilidad y restricciones', 'zLockCount': '{n} reglas de bloqueo', 'condSpawn': '• Requisitos de aparición', 'condNoLimit': '• Sin restricciones especiales de imperio u origen', 'condPossible': '• Requisitos de activación', 'condZeroLock': '🚫 No puede aparecer (Peso ×0)', 'rawCondSummary': 'Ver condiciones sin procesar del script (Avanzado)', 'secWeightMods': 'Modificadores de peso (marca para simular)', 'mutexTitle': 'Las éticas opuestas y la Conciencia Gestalt son mutuamente excluyentes', 'mutexPrefix': 'Exclusivo · ', 'secDownstream': 'Desbloqueos posteriores directos ({n})', 'downstreamSub': 'Tecnología / Ventaja siguiente', 'noDownstream': 'Sin nodos dependientes posteriores', 'edgeAnd': 'Requisito Y', 'edgeOr': 'Requisito O (cualquiera)', 'edgeApPot': 'Desbloqueo por Ventaja de Ascensión', 'edgeApBoost': 'Bono de peso por Ventaja de Ascensión'}, 'pl': {'pageTitle': 'Stellaris v4.6.1 — Interaktywne drzewko technologii i wniebowstąpienia', 'bootTitle': 'Drzewko technologii i wniebowstąpienia Stellaris', 'bootSub': 'Inicjalizacja topologii i pakietu językowego', 'bootLoad': 'Ładowanie pakietu językowego...', 'bootIndex': 'Budowanie indeksów zależności...', 'bootLayout': 'Obliczanie układu drzewka technologii...', 'bootEdges': 'Renderowanie połączeń i dopasowanie widoku...', 'bootDone': 'Gotowe', 'bootFallbackDone': 'Zainicjalizowano', 'navPortal': '← Portal', 'navTech': '★ Drzewko technologii Stellaris', 'navSubtitle': 'Automatycznie ze skryptów gry · Działa offline', 'brandTitle': 'Stellaris v4.6.1 · Drzewko technologii i wniebowstąpienia', 'tabEng': '⚙️ Inżynieria', 'tabPhy': '⚛️ Fizyka', 'tabSoc': '🧬 Społeczeństwo', 'tabAsc': '⭐ Zalety wniebowstąpienia', 'focusOnlyOn': '🌐 Powrót do pełnego drzewka', 'focusOnlyOff': '🎯 Skup się na gałęzi węzła', 'searchPlaceholder': 'Szukaj ({n} tech. / zalet / efektów / ID)...', 'searchNoMatch': 'Brak pasujących wyników dla obecnych filtrów', 'clearSel': 'Wyczyść', 'legendOrtho': 'Główne połączenie', 'legendGlow': 'Podświetlenie / Aktywne', 'legendOr': 'Wymaganie LUB (przerywane)', 'legendCross': 'Międzydziedzinowe', 'legendApBoost': 'Premia wagi od wniebowstąpienia', 'legendRare': 'Rzadka tech.', 'legendDangerous': 'Niebezpieczna tech.', 'centerSel': 'Wyśrodkuj', 'fitScreen': 'Dopasuj', 'closeBtn': '✕ Zamknij', 'jsonTitlePrefix': 'Wyodrębniony JSON skryptu: ', 'footerDisclaimer': 'Nieoficjalne narzędzie · Dane i ikony Stellaris © Paradox Interactive AB', 'metaSub': '{ver} · {tech} Tech. / {ap} Zalet / {bld} Budynków / {edge} Połączeń', 'areaZoneSuffix': ' — Kategorie', 'allCount': 'Wszystkie ({n})', 'empireMode': 'Imperium', 'empSettled': '🏛️ Osiadłe', 'empNomadic': '🚀 Koczownicze', 'empAll': 'Wszystkie', 'shipLabel': 'Statki', 'shipAll': 'Wszystkie', 'shipMech': 'Mechaniczne', 'shipBio': 'Biostatki', 'quickJump': 'Szybki skok', 'badgeNomadCompact': '🚀Kocz.', 'badgeNomadFull': '🚀 Tylko koczownicze', 'badgeNomadTitle': 'Dostępne tylko dla imperiów koczowniczych', 'badgeSettledCompact': '🏛️Osiad.', 'badgeSettledFull': '🏛️ Tylko osiadłe', 'badgeSettledTitle': 'Dostępne tylko dla imperiów osiadłych', 'badgeBioCompact': '🧬Bio', 'badgeBioFull': '🧬 Tylko biostatki', 'badgeBioTitle': 'Dostępne tylko dla imperiów z biostatkami', 'badgeMechCompact': '⚙️Mech.', 'badgeMechFull': '⚙️ Tylko statki mech.', 'badgeMechTitle': 'Dostępne tylko dla imperiów ze statkami mechanicznymi', 'pillHover': 'Podgląd', 'pillSelected': 'Wybrano', 'pillApBoost': 'Premia AP', 'pillOr': 'Wybór LUB', 'pillCrossOut': 'Odblok. w innej dziedzinie', 'pillDown': 'Następna', 'pillCrossIn': 'Wymag. z innej dziedziny', 'pillAndIn': 'Wymaganie I', 'jumpToTitle': 'Przejdź do „{name}”', 'backPillPrefix': '← Wróć: ', 'backPillTitle': 'Wróć do „{name}”', 'crossJumpLeft': '← Do {area}', 'crossJumpRight': 'Do {area} →', 'crossJumpTitle': 'Przełącz na {area} i wyśrodkuj na „{name}”', 'returnBtnTitle': 'Wróć do poprzedniego widoku', 'returnPrefix': '↩ Wróć: ', 'returnClearTitle': 'Wyczyść historię powrotów', 'zoneCrossInBadge': 'Wym.', 'zoneCrossInTitle': 'Wymagania międzydziedzinowe', 'zoneTierTitle': 'Poziom T{t}', 'zoneCrossOutBadge': 'Dalej', 'zoneCrossOutTitle': 'Odblokowania międzydziedzinowe', 'countItems': '{n} poz.', 'countTechs': '{n} tech.', 'subCols': '{n} kol.', 'isolatedBadge': 'Izolowane', 'isolatedTitle': 'Technologie izolowane · Bez wymagań i kontynuacji (T0→T5)', 'levelMain': 'Poziom L{r} (Tier T{r})', 'levelDeep': 'Poziom L{r} (Rozszerzony)', 'cardUnlockBld': '🏛️ Odblokowuje: {name}', 'cardUnlockBldMore': ' +{n} więcej', 'cardUnlockItem': 'Odblokowuje ({type}): {name}', 'cardUnlockItemMore': ' +{n} więcej', 'cardFallbackDesc': 'Kliknij, aby zobaczyć odblokowania i warunki', 'tagDangerous': 'Niebezp.', 'tagRare': 'Rzadka', 'tagRareFull': 'Rzadka technologia', 'tagDangerousFull': 'Niebezpieczna technologia', 'tagReqAp': 'Wym. ≥{n} AP', 'costAsc': 'Zaleta', 'costStart': 'Start', 'drawerFocusOn': '🌐 Powrót do pełnego drzewka', 'drawerFocusOff': '🎯 Skup się na gałęzi tego węzła', 'drawerSwitchArea': '↗ Przełącz na {label} ({kind})', 'drawerSwitchView': 'Widok', 'drawerSwitchDisc': 'Drzewko', 'secEffects': '✨ Efekty i modyfikatory (ze skryptów gry)', 'secEffectsFallback': 'Ta technologia głównie odblokowuje komponenty statków, megastruktury, rezolucje lub kolejne technologie (zobacz niżej).', 'secUnlocks': '🔓 Odblokowane budynki / komponenty / dzielnice / megastruktury', 'upkeepLabel': 'Utrzymanie', 'typeBuilding': 'Budynek', 'typeUnlock': 'Odblokowanie', 'kpiCost': 'Koszt badań', 'kpiBaseWeight': 'Waga bazowa', 'kpiSimWeight': 'Waga sym.', 'secPrereq': 'Wymagania (I + LUB)', 'noAndPrereq': 'Brak bezpośrednich wymagań I', 'orGroupTitle': '◇ Grupa LUB #{i} (dowolne)', 'locate': 'Pokaż', 'locateTitle': 'Przejdź do „{name}”', 'secEligibility': 'Warunki losowania i ograniczenia', 'zLockCount': '{n} reguł blokady', 'condSpawn': '• Warunki pojawienia się', 'condNoLimit': '• Brak szczególnych ograniczeń imperium lub pochodzenia', 'condPossible': '• Warunki aktywacji', 'condZeroLock': '🚫 Nie można wylosować (Waga ×0)', 'rawCondSummary': 'Pokaż surowe warunki ze skryptu (Zaawansowane)', 'secWeightMods': 'Modyfikatory wagi (zaznacz, aby symulować)', 'mutexTitle': 'Przeciwstawne etyki i Świadomość Gestalt wzajemnie się wykluczają', 'mutexPrefix': 'Wykluczające · ', 'secDownstream': 'Bezpośrednie kolejne odblokowania ({n})', 'downstreamSub': 'Kolejna technologia / zaleta', 'noDownstream': 'Brak zależnych kolejnych węzłów', 'edgeAnd': 'Wymaganie I', 'edgeOr': 'Wymaganie LUB (dowolne)', 'edgeApPot': 'Odblokowanie przez Zaletę Wniebowstąpienia', 'edgeApBoost': 'Premia wagi od Zalety Wniebowstąpienia'}, 'pt-BR': {'pageTitle': 'Stellaris v4.6.1 — Árvore Tecnológica e Vantagens de Ascensão', 'bootTitle': 'Árvore Tecnológica e Ascensão de Stellaris', 'bootSub': 'Inicializando topologia e pacote de idioma', 'bootLoad': 'Carregando pacote de idioma...', 'bootIndex': 'Construindo índices de dependências...', 'bootLayout': 'Calculando layout da árvore tecnológica...', 'bootEdges': 'Renderizando conexões e ajustando tela...', 'bootDone': 'Pronto', 'bootFallbackDone': 'Inicializado', 'navPortal': '← Portal', 'navTech': '★ Árvore Tecnológica Stellaris', 'navSubtitle': 'Extraído dos scripts do jogo · Funciona offline', 'brandTitle': 'Stellaris v4.6.1 · Árvore Tecnológica e Ascensão', 'tabEng': '⚙️ Engenharia', 'tabPhy': '⚛️ Física', 'tabSoc': '🧬 Sociedade', 'tabAsc': '⭐ Vantagens de Ascensão', 'focusOnlyOn': '🌐 Voltar à árvore completa', 'focusOnlyOff': '🎯 Focar linhagem do nó', 'searchPlaceholder': 'Pesquisar ({n} tecn. / vantagens / efeitos / ID)...', 'searchNoMatch': 'Nenhum item encontrado com os filtros atuais', 'clearSel': 'Limpar', 'legendOrtho': 'Conexão principal', 'legendGlow': 'Destaque / Ativo', 'legendOr': 'Pré-requisito OU (tracejado)', 'legendCross': 'Interdisciplinar', 'legendApBoost': 'Bônus de peso por Ascensão', 'legendRare': 'Tecn. rara', 'legendDangerous': 'Tecn. perigosa', 'centerSel': 'Centralizar', 'fitScreen': 'Ajustar', 'closeBtn': '✕ Fechar', 'jsonTitlePrefix': 'JSON extraído do script: ', 'footerDisclaimer': 'Ferramenta não oficial · Dados e ícones de Stellaris © Paradox Interactive AB', 'metaSub': '{ver} · {tech} Tecn. / {ap} Vantagens / {bld} Edifícios / {edge} Conexões', 'areaZoneSuffix': ' — Categorias', 'allCount': 'Todas ({n})', 'empireMode': 'Império', 'empSettled': '🏛️ Sedentário', 'empNomadic': '🚀 Nômade', 'empAll': 'Todos', 'shipLabel': 'Naves', 'shipAll': 'Todas', 'shipMech': 'Mecânicas', 'shipBio': 'Bionaves', 'quickJump': 'Salto rápido', 'badgeNomadCompact': '🚀Nômade', 'badgeNomadFull': '🚀 Apenas nômades', 'badgeNomadTitle': 'Disponível apenas para impérios nômades', 'badgeSettledCompact': '🏛️Sedent.', 'badgeSettledFull': '🏛️ Apenas sedentários', 'badgeSettledTitle': 'Disponível apenas para impérios sedentários', 'badgeBioCompact': '🧬Bio', 'badgeBioFull': '🧬 Apenas bionaves', 'badgeBioTitle': 'Disponível apenas para impérios com bionaves', 'badgeMechCompact': '⚙️Mec.', 'badgeMechFull': '⚙️ Apenas naves mecânicas', 'badgeMechTitle': 'Disponível apenas para impérios com naves mecânicas', 'pillHover': 'Prévia', 'pillSelected': 'Selecionado', 'pillApBoost': 'Bônus Ascensão', 'pillOr': 'Opção OU', 'pillCrossOut': 'Desbloqueio em outra área', 'pillDown': 'Seguinte', 'pillCrossIn': 'Requisito de outra área', 'pillAndIn': 'Requisito E', 'jumpToTitle': 'Ir para "{name}"', 'backPillPrefix': '← Voltar: ', 'backPillTitle': 'Voltar para "{name}"', 'crossJumpLeft': '← Ir para {area}', 'crossJumpRight': 'Ir para {area} →', 'crossJumpTitle': 'Alternar para {area} e centralizar em "{name}"', 'returnBtnTitle': 'Voltar à visualização anterior', 'returnPrefix': '↩ Voltar: ', 'returnClearTitle': 'Limpar histórico', 'zoneCrossInBadge': 'Req.', 'zoneCrossInTitle': 'Pré-requisitos interdisciplinares', 'zoneTierTitle': 'Nível T{t}', 'zoneCrossOutBadge': 'Próx.', 'zoneCrossOutTitle': 'Desbloqueios interdisciplinares', 'countItems': '{n} itens', 'countTechs': '{n} tecn.', 'subCols': '{n} col.', 'isolatedBadge': 'Isoladas', 'isolatedTitle': 'Tecnologias isoladas · Sem pré-requisitos ou continuação (T0→T5)', 'levelMain': 'Nível L{r} (Tier T{r})', 'levelDeep': 'Nível L{r} (Aprofundado)', 'cardUnlockBld': '🏛️ Desbloqueia {name}', 'cardUnlockBldMore': ' +{n} mais', 'cardUnlockItem': 'Desbloqueia ({type}): {name}', 'cardUnlockItemMore': ' +{n} mais', 'cardFallbackDesc': 'Clique para ver desbloqueios e condições', 'tagDangerous': 'Perigosa', 'tagRare': 'Rara', 'tagRareFull': 'Tecnologia rara', 'tagDangerousFull': 'Tecnologia perigosa', 'tagReqAp': 'Req. ≥{n} vantagens', 'costAsc': 'Ascensão', 'costStart': 'Inicial', 'drawerFocusOn': '🌐 Voltar à árvore completa', 'drawerFocusOff': '🎯 Focar linhagem deste nó', 'drawerSwitchArea': '↗ Mudar para {label} ({kind})', 'drawerSwitchView': 'Visão', 'drawerSwitchDisc': 'Árvore', 'secEffects': '✨ Efeitos e modificadores (scripts do jogo)', 'secEffectsFallback': 'Esta tecnologia desbloqueia principalmente componentes de nave, megaestruturas, resoluções ou tecnologias seguintes (veja abaixo).', 'secUnlocks': '🔓 Edifícios / Componentes / Distritos / Megaestruturas desbloqueados', 'upkeepLabel': 'Manutenção', 'typeBuilding': 'Edifício', 'typeUnlock': 'Desbloqueio', 'kpiCost': 'Custo de pesq.', 'kpiBaseWeight': 'Peso base', 'kpiSimWeight': 'Peso sim.', 'secPrereq': 'Pré-requisitos (E + OU)', 'noAndPrereq': 'Sem pré-requisitos E diretos', 'orGroupTitle': '◇ Grupo OU #{i} (qualquer um)', 'locate': 'Localizar', 'locateTitle': 'Ir para "{name}"', 'secEligibility': 'Elegibilidade e restrições', 'zLockCount': '{n} regras de bloqueio', 'condSpawn': '• Requisitos de aparição', 'condNoLimit': '• Sem restrições especiais de império ou origem', 'condPossible': '• Requisitos de ativação', 'condZeroLock': '🚫 Não pode ser sorteada (Peso ×0)', 'rawCondSummary': 'Ver condições brutas do script (Avançado)', 'secWeightMods': 'Modificadores de peso (marque para simular)', 'mutexTitle': 'Éticas opostas e Consciência Gestalt são mutuamente exclusivas', 'mutexPrefix': 'Exclusivo · ', 'secDownstream': 'Desbloqueios seguintes diretos ({n})', 'downstreamSub': 'Tecnologia / Vantagem seguinte', 'noDownstream': 'Sem nós dependentes seguintes', 'edgeAnd': 'Pré-requisito E', 'edgeOr': 'Pré-requisito OU (qualquer um)', 'edgeApPot': 'Desbloqueio por Vantagem de Ascensão', 'edgeApBoost': 'Bônus de peso por Vantagem de Ascensão'}}


def discover_localisation_langs(root: Path) -> list[dict[str, Any]]:
    loc_root = root / 'localisation'
    if not loc_root.exists():
        return []
    found: list[dict[str, Any]] = []
    for sub in sorted(loc_root.iterdir()):
        if not sub.is_dir():
            continue
        folder = sub.name
        if not any(sub.rglob('*.yml')):
            continue
        reg = LANG_REGISTRY.get(folder)
        if reg:
            entry = dict(reg)
            entry['folder'] = folder
        else:
            code = re.sub(r'[^a-zA-Z0-9_-]', '_', folder).lower()
            entry = {
                'code': code,
                'label': folder,
                'htmlLang': code,
                'prefixes': [code],
                'order': 100,
                'folder': folder,
            }
        entry['file'] = f'./langs/lang_{entry["code"]}.js'
        found.append(entry)
    found.sort(key=lambda x: (x['order'], x['code']))
    return found


def build_single_lang_pack(
    root: Path,
    lang_entry: dict[str, Any],
    all_nodes: list[dict[str, Any]],
    variables: dict[str, float],
    scripted_triggers: dict[str, list[Any]],
    inline_loader: InlineScriptLoader,
    weapon_csv: dict[str, dict[str, float]],
    extra_dirs: list[tuple[str, str, str]],
    en_fallback: dict[str, Any] | None = None,
) -> dict[str, Any]:
    code = lang_entry['code']
    folder = lang_entry['folder']
    extractor_lang = 'zh' if code == 'zh' else 'en'
    loc_map = load_localisation(root / 'localisation' / folder, lang=extractor_lang, variables=variables)
    loc_lower = build_loc_lower(loc_map)

    nodes_out: dict[str, dict[str, Any]] = {}
    cond_loc_out: dict[str, str] = {}
    if loc_map:
        techs_l = extract_technologies(root, variables, loc_map, loc_lower, None, scripted_triggers, inline_loader, lang=extractor_lang)
        perks_l = extract_ascension_perks(root, variables, loc_map, loc_lower, None, scripted_triggers, inline_loader, lang=extractor_lang)
        blds_l = extract_buildings(root, loc_map, None, variables, loc_lower, inline_loader, lang=extractor_lang)

        for n_l in techs_l + perks_l:
            nodes_out[n_l['id']] = {
                'name': n_l['name'],
                'desc': (n_l.get('desc') or '')[:220],
                'cat': n_l.get('category_name') or n_l.get('category') or '',
                'eff': list(n_l.get('effects') or []),
                'blds': {},
                'unlocks': {},
            }

        for b_l in blds_l:
            for tid in b_l['prerequisites']:
                if tid in nodes_out:
                    be: dict[str, Any] = {'name': b_l['name']}
                    for dk in ('desc', 'stats', 'effects', 'upkeep', 'produces'):
                        if b_l.get(dk):
                            be[dk] = b_l[dk]
                    nodes_out[tid]['blds'][b_l['id']] = be

        en_type_map = {
            'component_templates': 'Ship Component',
            'starbase_buildings': 'Starbase Building',
            'starbase_modules': 'Starbase Module',
            'deposits': 'Blocker Clearance',
            'armies': 'Army',
            'districts': 'District',
            'edicts': 'Edict',
            'megastructures': 'Megastructure',
            'ship_sizes': 'Ship Class',
            'decisions': 'Decision',
            'resolutions': 'Galactic Resolution',
            'traits': 'Species Trait',
        }
        for sub, zh_type, prefix in extra_dirs:
            type_label = zh_type if code == 'zh' else en_type_map.get(sub, sub)
            sdir = root / 'common' / sub
            if not sdir.exists():
                continue
            for txt in sorted(sdir.glob('*.txt')):
                ast = parse_file(txt)
                local_vars = _collect_local_vars(ast, variables)
                for it in ast:
                    if it[0] != 'kv' or not isinstance(it[3], list):
                        continue
                    block = _expand_inline_recursive(it[3], inline_loader)
                    if sub == 'component_templates':
                        eid = get_first(block, 'key')
                        if not isinstance(eid, str):
                            continue
                    else:
                        eid = it[1]
                    if eid.startswith('@') or (prefix and not eid.startswith(prefix)):
                        continue
                    p_and, _ = parse_prerequisites_block(get_first(block, 'prerequisites'))
                    show_in = get_first(block, 'show_in_tech')
                    if isinstance(show_in, str) and show_in.startswith('tech_') and show_in not in p_and:
                        p_and.append(show_in)
                    if not p_and:
                        continue
                    cset = get_first(block, 'component_set') if sub == 'component_templates' else None
                    ename = (
                        loc_map.get(eid)
                        or (loc_map.get(cset) if isinstance(cset, str) else None)
                        or loc_map.get(f'edict_{eid}')
                        or loc_map.get(f'sm_{eid}')
                        or loc_map.get(f'sb_{eid}')
                        or eid
                    )
                    details_l = extract_unlockable_details(
                        sub, eid, block, local_vars, loc_map, loc_lower,
                        weapon_csv=weapon_csv if sub == 'component_templates' else None,
                        cset=cset if isinstance(cset, str) else None,
                        lang=extractor_lang,
                        root=root,
                    )
                    if code == 'zh':
                        eff_str = f'允许清除障碍：{ename}' if sub == 'deposits' else f'解锁{type_label}：{ename}'
                    else:
                        eff_str = f'Clear Blocker: {ename}' if sub == 'deposits' else f'Unlocks {type_label}: {ename}'
                    for tid in p_and:
                        if tid in nodes_out:
                            eff_list = nodes_out[tid]['eff']
                            if eff_str not in eff_list and len(eff_list) < 12:
                                eff_list.append(eff_str)
                            u_map = nodes_out[tid]['unlocks']
                            if eid not in u_map:
                                u_entry: dict[str, Any] = {'name': ename, 'type': type_label}
                                u_entry.update(details_l)
                                u_map[eid] = u_entry
                            else:
                                for dk in ('desc', 'stats', 'effects'):
                                    if not u_map[eid].get(dk) and details_l.get(dk):
                                        u_map[eid][dk] = details_l[dk]

        cond_loc_out = extract_cond_loc_map(all_nodes, loc_map, loc_lower, lang=extractor_lang, scripted_triggers=scripted_triggers)

    # Merge English fallback for missing keys in non-English packs
    if en_fallback and code != 'en':
        en_nodes = en_fallback.get('nodes') or {}
        en_cond = en_fallback.get('condLoc') or {}
        for k, v in en_cond.items():
            if not cond_loc_out.get(k):
                cond_loc_out[k] = v
        for nid, en_nd in en_nodes.items():
            cur = nodes_out.get(nid)
            if not cur:
                nodes_out[nid] = dict(en_nd)
                continue
            if not cur.get('name') or cur['name'] == nid:
                cur['name'] = en_nd.get('name', nid)
            if not cur.get('desc') and en_nd.get('desc'):
                cur['desc'] = en_nd['desc']
            if not cur.get('cat') and en_nd.get('cat'):
                cur['cat'] = en_nd['cat']
            if not cur.get('eff') and en_nd.get('eff'):
                cur['eff'] = list(en_nd['eff'])
            en_blds = en_nd.get('blds') or {}
            if en_blds:
                cur_blds = cur.setdefault('blds', {})
                for bid, eb in en_blds.items():
                    if bid not in cur_blds:
                        cur_blds[bid] = dict(eb)
                    elif not cur_blds[bid].get('name') or cur_blds[bid]['name'] == bid:
                        cur_blds[bid]['name'] = eb.get('name', bid)
            en_unlocks = en_nd.get('unlocks') or {}
            if en_unlocks:
                cur_u = cur.setdefault('unlocks', {})
                for uid, eu in en_unlocks.items():
                    if uid not in cur_u:
                        cur_u[uid] = dict(eu)
                    elif not cur_u[uid].get('name') or cur_u[uid]['name'] == uid:
                        cur_u[uid]['name'] = eu.get('name', uid)

    for nid, ndata in nodes_out.items():
        ndata['eff'] = (ndata.get('eff') or [])[:10]
        if not ndata.get('blds'):
            ndata.pop('blds', None)
        if not ndata.get('unlocks'):
            ndata.pop('unlocks', None)

    ui_dict = dict(UI_I18N_BASE['en'])
    if code in UI_I18N_BASE:
        ui_dict.update(UI_I18N_BASE[code])
    areas_dict = dict(AREA_LABELS_I18N['en'])
    if code in AREA_LABELS_I18N:
        areas_dict.update(AREA_LABELS_I18N[code])

    return {
        'meta': {
            'lang': code,
            'label': lang_entry['label'],
            'htmlLang': lang_entry['htmlLang'],
            'loc_keys_loaded': len(loc_map),
            'cond_loc_keys': len(cond_loc_out),
            'node_count': len(nodes_out),
        },
        'ui': ui_dict,
        'areas': areas_dict,
        'nodes': nodes_out,
        'condLoc': cond_loc_out,
    }


def build_dataset(root: Path) -> dict[str, Any]:
    version_info = {}
    vpath = root / 'launcher-settings.json'
    if vpath.exists():
        try:
            vdata = json.loads(vpath.read_text(encoding='utf-8-sig'))
            version_info = {k: vdata[k] for k in ('gameId', 'version', 'rawVersion') if k in vdata}
        except Exception:
            pass

    variables = load_variables(root)
    loc = load_localisation(root / 'localisation' / 'simp_chinese')
    loc_lower = build_loc_lower(loc)
    icon_resolver = IconResolver(root)
    scripted_triggers = load_scripted_triggers(root)
    inline_loader = InlineScriptLoader(root)
    techs = extract_technologies(root, variables, loc, loc_lower, icon_resolver, scripted_triggers, inline_loader)
    perks = extract_ascension_perks(root, variables, loc, loc_lower, icon_resolver, scripted_triggers, inline_loader)
    buildings = extract_buildings(root, loc, icon_resolver, variables, loc_lower, inline_loader)
    weapon_csv = load_weapon_csv_stats(root)

    all_nodes = techs + perks
    prop_stats = propagate_exclusive_modes(all_nodes)
    node_map = {n['id']: n for n in all_nodes}

    for b in buildings:
        for tid in b['prerequisites']:
            if tid in node_map:
                b_entry: dict[str, Any] = {
                    'id': b['id'],
                    'name': b['name'],
                    'icon': b.get('icon', ''),
                    'upkeep': b['upkeep'],
                    'produces': b['produces'],
                }
                for dk in ('desc', 'stats', 'effects'):
                    if b.get(dk):
                        b_entry[dk] = b[dk]
                node_map[tid]['unlocked_buildings'].append(b_entry)

    # Generic auto-scanner for ALL Paradox unlockables across common/
    extra_dirs = [
        ('component_templates', '舰船组件', ''),
        ('starbase_buildings', '星基建筑', ''),
        ('starbase_modules', '星基模块', ''),
        ('deposits', '清除障碍', 'd_'),
        ('armies', '陆军兵种', ''),
        ('districts', '区划', 'district_'),
        ('edicts', '法令', ''),
        ('megastructures', '巨构', ''),
        ('ship_sizes', '舰船', ''),
        ('decisions', '决议', 'decision_'),
        ('resolutions', '星海决议', ''),
        ('traits', '物种特质', 'trait_'),
    ]
    # Pre-load component_sets icons so component_templates can inherit their set's icon
    comp_set_raw_icons: dict[str, str] = {}
    cset_dir = root / 'common' / 'component_sets'
    if cset_dir.exists():
        for ctxt in sorted(cset_dir.glob('*.txt')):
            for cit in parse_file(ctxt):
                if cit[0] == 'kv' and cit[1] == 'component_set' and isinstance(cit[3], list):
                    ckey = get_first(cit[3], 'key')
                    cico = get_first(cit[3], 'icon')
                    if isinstance(ckey, str) and isinstance(cico, str) and cico.strip():
                        comp_set_raw_icons.setdefault(ckey.lower(), cico.strip())

    def _expand_block_inline(blk: list[Any], depth: int = 0) -> list[Any]:
        if depth > 4:
            return blk
        out_blk: list[Any] = []
        for entry in blk:
            if entry[0] == 'kv' and entry[1] == 'inline_script':
                expanded = inline_loader.resolve(entry[3])
                if expanded:
                    out_blk.extend(_expand_block_inline(expanded, depth + 1))
                continue
            out_blk.append(entry)
        return out_blk

    # Track resolved icons across files so bio-ship & starbase/waystation variants can inherit sibling icons
    comp_icon_by_key: dict[str, str] = {}
    sb_icon_by_key: dict[str, str] = {}
    pending_bio_unlocks: list[tuple[dict[str, Any], str, str | None]] = []
    pending_sb_unlocks: list[tuple[dict[str, Any], str, str | None]] = []

    for sub, zh_type, prefix in extra_dirs:
        sdir = root / 'common' / sub
        if not sdir.exists():
            continue
        for txt in sorted(sdir.glob('*.txt')):
            ast = parse_file(txt)
            local_vars = _collect_local_vars(ast, variables)
            for it in ast:
                if it[0] != 'kv' or not isinstance(it[3], list):
                    continue
                block = _expand_inline_recursive(it[3], inline_loader)
                # component_templates uses weapon_component_template = { key = "..." }
                if sub == 'component_templates':
                    eid = get_first(block, 'key')
                    if not isinstance(eid, str):
                        continue
                else:
                    eid = it[1]
                if eid.startswith('@') or (prefix and not eid.startswith(prefix)):
                    continue
                cset = get_first(block, 'component_set') if sub == 'component_templates' else None
                cset_raw_icon = comp_set_raw_icons.get(cset.lower()) if isinstance(cset, str) else None
                raw_icon = get_first(block, 'icon')
                item_icon = icon_resolver.resolve_unlockable(sub, eid, raw_icon, cset, cset_raw_icon)
                if sub == 'component_templates' and item_icon:
                    for seed in (eid, cset if isinstance(cset, str) else ''):
                        for var in IconResolver._component_base_variants(seed):
                            comp_icon_by_key.setdefault(var.lower(), item_icon)
                elif sub in ('starbase_buildings', 'starbase_modules') and item_icon:
                    for seed in (eid, raw_icon if isinstance(raw_icon, str) else ''):
                        for var in IconResolver._starbase_base_variants(seed):
                            sb_icon_by_key.setdefault(var.lower(), item_icon)

                p_and, _ = parse_prerequisites_block(get_first(block, 'prerequisites'))
                show_in = get_first(block, 'show_in_tech')
                if isinstance(show_in, str) and show_in.startswith('tech_') and show_in not in p_and:
                    p_and.append(show_in)
                if not p_and:
                    continue
                # Resolve Chinese name (also check sm_ / sb_ / edict_ prefixes & component_set)
                ename = (
                    loc.get(eid)
                    or (loc.get(cset) if isinstance(cset, str) else None)
                    or loc.get(f'edict_{eid}')
                    or loc.get(f'sm_{eid}')
                    or loc.get(f'sb_{eid}')
                    or eid
                )
                details = extract_unlockable_details(
                    sub, eid, block, local_vars, loc, loc_lower,
                    weapon_csv=weapon_csv if sub == 'component_templates' else None,
                    cset=cset if isinstance(cset, str) else None,
                    root=root,
                )
                verb = '允许清除障碍' if sub == 'deposits' else f'解锁{zh_type}'
                eff_str = f'{verb}：{ename}'
                for tid in p_and:
                    if tid in node_map:
                        eff_list = node_map[tid].setdefault('effects', [])
                        if eff_str not in eff_list and len(eff_list) < 12:
                            eff_list.append(eff_str)
                        u_list = node_map[tid].setdefault('unlocked_items', [])
                        existing = next((u for u in u_list if u['type'] == zh_type and u['name'] == ename), None)
                        if existing is None:
                            if len(u_list) < 24:
                                u_obj: dict[str, Any] = {
                                    'id': eid,
                                    'name': ename,
                                    'kind': sub,
                                    'type': zh_type,
                                    'icon': item_icon,
                                }
                                u_obj.update(details)
                                u_list.append(u_obj)
                                if sub == 'component_templates' and not item_icon:
                                    pending_bio_unlocks.append((u_obj, eid, cset if isinstance(cset, str) else None))
                                elif sub in ('starbase_buildings', 'starbase_modules') and not item_icon:
                                    pending_sb_unlocks.append((u_obj, eid, raw_icon if isinstance(raw_icon, str) else None))
                        else:
                            if not existing.get('icon') and item_icon:
                                existing['icon'] = item_icon
                            for dk in ('desc', 'stats', 'effects'):
                                if not existing.get(dk) and details.get(dk):
                                    existing[dk] = details[dk]

    # Second-pass sibling fallback for bio-ship components whose non-bio sibling was parsed later
    for u_obj, eid, cset in pending_bio_unlocks:
        if u_obj.get('icon'):
            continue
        for seed in (eid, cset or ''):
            for var in IconResolver._component_base_variants(seed):
                hit = comp_icon_by_key.get(var.lower())
                if hit:
                    u_obj['icon'] = hit
                    break
            if u_obj.get('icon'):
                break

    # Second-pass sibling fallback for starbase buildings/modules (e.g. waystation_* <-> starbase_*)
    for u_obj, eid, raw_icon in pending_sb_unlocks:
        if u_obj.get('icon'):
            continue
        for seed in (raw_icon or '', eid):
            for var in IconResolver._starbase_base_variants(seed):
                hit = sb_icon_by_key.get(var.lower())
                if hit:
                    u_obj['icon'] = hit
                    break
            if u_obj.get('icon'):
                break

    edges: list[dict[str, Any]] = []
    seen_edges: set[tuple[str, str, str]] = set()

    def add_edge(src: str, tgt: str, rel: str, note: str) -> None:
        key = (src, tgt, rel)
        if key in seen_edges or src not in node_map or tgt not in node_map:
            return
        seen_edges.add(key)
        edges.append({'source': src, 'target': tgt, 'relation': rel, 'note': note})

    for n in all_nodes:
        for p in n.get('prereq_and', []):
            add_edge(p, n['id'], 'prereq_and', 'AND 硬前置')
        for grp in n.get('prereq_or_groups', []):
            for p in grp:
                add_edge(p, n['id'], 'prereq_or', 'OR 任选其一前置')
        for link in n.get('ap_links', []):
            if link['raw_factor'] == 'potential':
                add_edge(link['ap_id'], n['id'], 'prereq_and', '飞升 potential 硬解锁')
            else:
                add_edge(link['ap_id'], n['id'], 'ap_boost', f"飞升抽卡权重加成 (×{link['factor'] or link['raw_factor']})")

    localized_count = sum(1 for n in all_nodes if n['name'] != n['id'])
    with_effects_count = sum(1 for n in all_nodes if n.get('effects') or n.get('unlocked_buildings') or n.get('unlocked_items'))
    nodes_with_icon = sum(1 for n in all_nodes if n.get('icon'))
    blds_with_icon = sum(1 for b in buildings if b.get('icon'))
    unlocks_with_icon = sum(1 for n in all_nodes for u in n.get('unlocked_items', []) if u.get('icon'))

    cond_loc = extract_cond_loc_map(all_nodes, loc, loc_lower, lang='zh', scripted_triggers=scripted_triggers)

    # ---- Full automated multi-language localisation packs ----
    discovered_langs = discover_localisation_langs(root)
    lang_packs: dict[str, dict[str, Any]] = {}
    en_entry = next((le for le in discovered_langs if le['code'] == 'en'), None)
    en_fallback_pack: dict[str, Any] | None = None
    if en_entry:
        en_fallback_pack = build_single_lang_pack(
            root, en_entry, all_nodes, variables, scripted_triggers, inline_loader, weapon_csv, extra_dirs, en_fallback=None
        )
        lang_packs['en'] = en_fallback_pack
    for le in discovered_langs:
        if le['code'] == 'en':
            continue
        lang_packs[le['code']] = build_single_lang_pack(
            root, le, all_nodes, variables, scripted_triggers, inline_loader, weapon_csv, extra_dirs, en_fallback=en_fallback_pack
        )
    lang_manifest = [
        {
            'code': le['code'],
            'label': le['label'],
            'htmlLang': le['htmlLang'],
            'file': le['file'],
            'prefixes': le['prefixes'],
        }
        for le in discovered_langs
        if le['code'] in lang_packs
    ]

    return {
        'meta': {
            'cond_loc_keys': len(cond_loc),
            'languages': [m['code'] for m in lang_manifest],
            'language_count': len(lang_manifest),
            'game': version_info.get('gameId', 'stellaris'),
            'version': version_info.get('version', 'Corona Borealis v4.6.1'),
            'variables_loaded': len(variables),
            'loc_keys_loaded': len(loc),
            'tech_count': len(techs),
            'ascension_perk_count': len(perks),
            'building_count': len(buildings),
            'edge_count': len(edges),
            'localized_count': localized_count,
            'with_effects_count': with_effects_count,
            'icons_indexed': icon_resolver.total_icons,
            'gfx_sprites_loaded': icon_resolver.total_gfx_sprites,
            'gfx_sprites_matched': len(icon_resolver.gfx_map),
            'nodes_with_icon': nodes_with_icon,
            'buildings_with_icon': blds_with_icon,
            'unlocks_with_icon': unlocks_with_icon,
            'scripted_triggers_loaded': len(scripted_triggers),
            'nomad_propagated': prop_stats['nomad_propagated'],
            'ship_propagated': prop_stats['ship_propagated'],
        },
        'nodes': all_nodes,
        'edges': edges,
        'buildings': buildings,
        'cond_loc': cond_loc,
        'lang_manifest': lang_manifest,
        'lang_packs': lang_packs,
    }





HTML_TEMPLATE = r'''<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <meta name="google-site-verification" content="clIc6aBYqjXnvLq2-kN1_1jUdBIP3DSnIRxmjREwE5M" />
  <title>Stellaris Interactive Tech Tree & Ascension Perks</title>
  <style>
    :root {
      --bg-base: #090d16;
      --bg-surface: #0f1624;
      --bg-card: #131c2e;
      --bg-card-hover: #19253d;
      --border-subtle: rgba(148, 163, 184, 0.14);
      --border-strong: rgba(148, 163, 184, 0.3);
      --text-primary: #f1f5f9;
      --text-secondary: #94a3b8;
      --text-muted: #64748b;
      --accent-cyan: #38bdf8;
      --accent-orange: #f97316;
      --accent-rose: #f43f5e;
      --accent-green: #10b981;
      --accent-gold: #facc15;
      --accent-purple: #a855f7;
      --font-sans: "Inter", "PingFang SC", "Microsoft YaHei", "Noto Sans SC", -apple-system, sans-serif;
      --font-mono: "JetBrains Mono", "Fira Code", Consolas, monospace;
      --drawer-width: 440px;
    }
    * { box-sizing: border-box; margin: 0; padding: 0; }
    html, body { width: 100%; height: 100%; overflow: hidden; background: var(--bg-base); color: var(--text-primary); font-family: var(--font-sans); font-size: 13px; line-height: 1.45; }
    ::-webkit-scrollbar { width: 6px; height: 6px; }
    ::-webkit-scrollbar-track { background: transparent; }
    ::-webkit-scrollbar-thumb { background: #26344d; border-radius: 99px; }

    .app-shell { display: flex; flex-direction: column; width: 100vw; height: 100vh; overflow: hidden; }
    .top-header {
      flex-shrink: 0; display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between;
      gap: 10px; padding: 8px 16px; background: rgba(15, 22, 36, 0.96); border-bottom: 1px solid var(--border-subtle); z-index: 40;
    }
    .brand-group { display: flex; align-items: center; gap: 10px; }
    .brand-logo {
      width: 30px; height: 30px; border-radius: 8px; background: linear-gradient(135deg, #0284c7, #6366f1);
      display: flex; align-items: center; justify-content: center; font-weight: 800; color: #fff;
    }
    .brand-title { font-size: 14px; font-weight: 700; }
    .brand-sub { font-size: 11px; color: var(--text-muted); font-family: var(--font-mono); }

    .view-tabs {
      display: inline-flex; background: #0b111e; border: 1px solid var(--border-strong); border-radius: 9px; padding: 3px; gap: 3px; flex-wrap: wrap;
    }
    .tab-btn {
      border: none; background: transparent; color: var(--text-secondary); padding: 5px 10px; border-radius: 6px;
      font-size: 12px; font-weight: 600; cursor: pointer; transition: all 0.15s;
    }
    .tab-btn:hover { color: var(--text-primary); background: rgba(255,255,255,0.05); }
    .tab-btn.active { background: rgba(56,189,248,0.18); color: #7dd3fc; box-shadow: inset 0 0 0 1px rgba(56,189,248,0.45); }
    .tab-btn.active-soc { background: rgba(16,185,129,0.18); color: #6ee7b7; box-shadow: inset 0 0 0 1px rgba(16,185,129,0.45); }
    .tab-btn.active-eng { background: rgba(245,158,11,0.18); color: #fcd34d; box-shadow: inset 0 0 0 1px rgba(245,158,11,0.45); }
    .tab-btn.active-asc { background: rgba(250,204,21,0.18); color: #fef08a; box-shadow: inset 0 0 0 1px rgba(250,204,21,0.45); }

    .header-actions { display: flex; align-items: center; gap: 8px; position: relative; }
    .search-wrap { position: relative; }
    .search-input {
      background: #0b111e; border: 1px solid var(--border-subtle); border-radius: 7px; color: var(--text-primary);
      padding: 5px 10px 5px 26px; font-size: 12px; width: 215px; outline: none;
    }
    .search-input:focus { border-color: var(--accent-cyan); }
    .search-icon { position: absolute; left: 8px; top: 6px; color: var(--text-muted); font-size: 12px; pointer-events: none; }
    .search-dropdown {
      position: absolute; top: 32px; right: 0; width: 340px; max-height: 360px; overflow-y: auto;
      background: #0f172a; border: 1px solid var(--border-strong); border-radius: 10px;
      box-shadow: 0 14px 36px rgba(0,0,0,0.65); z-index: 90; display: none;
    }
    .search-dropdown.open { display: block; }
    .search-item {
      padding: 8px 11px; border-bottom: 1px solid var(--border-subtle); cursor: pointer;
      display: flex; justify-content: space-between; align-items: center; gap: 8px;
    }
    .search-item:hover { background: rgba(56,189,248,0.12); }

    .btn-ghost {
      background: rgba(255,255,255,0.03); border: 1px solid var(--border-subtle); color: var(--text-secondary);
      padding: 5px 10px; border-radius: 7px; font-size: 12px; cursor: pointer; white-space: nowrap;
    }
    .btn-ghost:hover { background: rgba(255,255,255,0.08); color: var(--text-primary); }
    .btn-ghost.active-toggle {
      background: rgba(168,85,247,0.2); border-color: rgba(168,85,247,0.6); color: #e9d5ff; font-weight: 600;
    }
    .edge-jump-layer {
      position: absolute; top: 0; left: 0; width: 100%; height: 100%;
      pointer-events: none; z-index: 36;
    }
    .edge-jump-pill {
      position: absolute; pointer-events: auto;
      display: inline-flex; align-items: center; gap: 4px;
      height: 22px; padding: 0 9px; border-radius: 99px;
      font-size: 10.5px; font-weight: 600; line-height: 1;
      white-space: nowrap; max-width: 176px; overflow: hidden; text-overflow: ellipsis;
      background: rgba(11, 17, 30, 0.94); color: #e2e8f0;
      border: 1px solid rgba(56, 189, 248, 0.58);
      box-shadow: 0 4px 12px rgba(0, 0, 0, 0.55), 0 0 8px rgba(56, 189, 248, 0.22);
      cursor: pointer; transition: transform 0.14s, background 0.14s, border-color 0.14s;
    }
    .edge-jump-pill.end-target {
      transform: translateX(-100%);
      border-color: rgba(249, 115, 22, 0.65);
      color: #fed7aa;
      box-shadow: 0 4px 12px rgba(0, 0, 0, 0.55), 0 0 8px rgba(249, 115, 22, 0.22);
    }
    .edge-jump-pill.is-cross {
      border-color: rgba(244, 114, 182, 0.72);
      color: #fbcfe8;
    }
    .edge-jump-pill:hover {
      background: rgba(30, 41, 59, 0.98);
      border-color: #7dd3fc; color: #fff;
      z-index: 42;
    }
    .edge-jump-pill.end-target:hover {
      border-color: #fb923c; color: #fff;
    }
    .floating-return-bar {
      position: absolute; top: 14px; right: 14px; z-index: 38;
      display: none; align-items: center; gap: 6px;
      background: rgba(15, 22, 36, 0.95); backdrop-filter: blur(8px);
      border: 1px solid rgba(56, 189, 248, 0.52); border-radius: 99px;
      padding: 4px 6px 4px 8px;
      box-shadow: 0 8px 24px rgba(0, 0, 0, 0.52), 0 0 12px rgba(56, 189, 248, 0.18);
    }
    .floating-return-bar.open { display: inline-flex; }
    .return-jump-btn {
      border: none; background: transparent; color: #7dd3fc;
      font-size: 12px; font-weight: 700; cursor: pointer;
      display: inline-flex; align-items: center; gap: 6px;
      padding: 3px 6px; border-radius: 99px; white-space: nowrap;
    }
    .return-jump-btn:hover { background: rgba(56, 189, 248, 0.16); color: #e0f2fe; }
    .return-stack-badge {
      font-family: var(--font-mono); font-size: 10px; padding: 1px 6px; border-radius: 99px;
      background: rgba(56, 189, 248, 0.18); color: #bae6fd;
    }
    .return-clear-btn {
      border: none; background: transparent; color: var(--text-muted);
      font-size: 11px; cursor: pointer; padding: 3px 6px; border-radius: 99px;
    }
    .return-clear-btn:hover { color: var(--text-primary); background: rgba(255, 255, 255, 0.08); }
    .dag-node.jump-flash {
      box-shadow: 0 0 0 3px rgba(56, 189, 248, 0.9), 0 0 28px rgba(56, 189, 248, 0.55) !important;
    }
    .iso-tier-col {
      position: absolute; border-radius: 10px;
      border: 1px solid rgba(148, 163, 184, 0.12);
      background: rgba(15, 22, 36, 0.36); pointer-events: none;
    }
    .iso-tier-col-header {
      height: 30px; padding: 0 10px; font-size: 11px; font-weight: 700;
      display: flex; align-items: center; gap: 6px;
      border-bottom: 1px dashed rgba(148, 163, 184, 0.14);
      color: var(--text-secondary);
    }
    .iso-cat-badge {
      position: absolute; height: 20px; padding: 0 8px; border-radius: 99px;
      font-size: 10px; font-weight: 700; pointer-events: none;
      display: inline-flex; align-items: center; gap: 5px;
      background: rgba(9, 13, 22, 0.82); border: 1px solid rgba(148, 163, 184, 0.24);
      white-space: nowrap;
    }
    .btn-switch-area {
      flex: 1; padding: 7px 10px; border-radius: 8px;
      border: 1px solid rgba(244, 114, 182, 0.58);
      background: rgba(244, 114, 182, 0.15); color: #fbcfe8;
      font-size: 12px; font-weight: 700; cursor: pointer;
    }
    .btn-switch-area:hover { background: rgba(244, 114, 182, 0.26); color: #fff; }

    .sub-toolbar {
      flex-shrink: 0; display: flex; align-items: center; justify-content: space-between; gap: 10px;
      padding: 6px 16px; background: rgba(11, 17, 30, 0.92); border-bottom: 1px solid var(--border-subtle); overflow-x: auto; z-index: 35;
    }
    .bar-group { display: flex; align-items: center; gap: 6px; flex-shrink: 0; }
    .bar-label { font-size: 11px; font-weight: 700; color: var(--text-muted); white-space: nowrap; }
    .chip-btn {
      background: rgba(255,255,255,0.03); border: 1px solid var(--border-subtle); color: var(--text-secondary);
      padding: 3.5px 9px; border-radius: 99px; font-size: 11.5px; cursor: pointer; white-space: nowrap;
    }
    .chip-btn:hover { background: rgba(255,255,255,0.08); color: var(--text-primary); }
    .chip-btn.active { background: rgba(56,189,248,0.18); border-color: #38bdf8; color: #7dd3fc; font-weight: 600; }
    .chip-btn.active-gold { background: rgba(250,204,21,0.18); border-color: #facc15; color: #fef08a; font-weight: 600; }

    .workspace { flex: 1; display: flex; position: relative; overflow: hidden; }
    .canvas-viewport {
      flex: 1; position: relative; overflow: hidden; cursor: grab;
      background-color: var(--bg-base);
      background-image: radial-gradient(rgba(148, 163, 184, 0.12) 1px, transparent 1px);
      background-size: 24px 24px;
    }
    .canvas-viewport:active { cursor: grabbing; }
    .canvas-world { position: absolute; top: 0; left: 0; transform-origin: 0 0; will-change: transform; }
    .edges-svg { position: absolute; top: 0; left: 0; overflow: visible; pointer-events: none; }

    /* Subcategory Column Zones + Tier Row Bands */
    .cat-zone {
      position: absolute; top: 14px; border-radius: 12px;
      border: 1px solid rgba(148, 163, 184, 0.1); pointer-events: none;
    }
    .cat-zone-header {
      position: sticky; top: 0; padding: 8px 12px; font-size: 12px; font-weight: 700;
      display: flex; align-items: center; gap: 7px; border-bottom: 1px dashed rgba(148,163,184,0.12);
    }
    .tier-band {
      position: absolute; left: 16px; border-radius: 10px;
      border-top: 1px dashed rgba(148, 163, 184, 0.14); pointer-events: none;
    }
    .tier-band-label {
      position: absolute; top: 8px; left: 8px; font-size: 11px; font-weight: 700; color: var(--text-muted);
      display: flex; align-items: center; gap: 6px;
    }
    .tier-badge {
      font-family: var(--font-mono); font-size: 10px; padding: 1px 6px; border-radius: 4px;
      background: rgba(56,189,248,0.14); color: var(--accent-cyan); border: 1px solid rgba(56,189,248,0.28);
    }
    .rank-col {
      position: absolute; top: 16px; border-radius: 12px;
      border: 1px solid rgba(148, 163, 184, 0.16);
      background: rgba(15, 22, 36, 0.26); pointer-events: none;
    }
    .rank-subcol-divider {
      position: absolute; top: 44px; bottom: 12px; width: 0;
      border-left: 1px dashed rgba(148, 163, 184, 0.14); pointer-events: none;
    }
    .rank-col.is-bridge {
      background: rgba(232, 121, 249, 0.06);
      border-color: rgba(232, 121, 249, 0.4);
      border-style: dashed;
    }
    .rank-col-header {
      height: 40px; padding: 0 12px; font-size: 12px; font-weight: 700;
      display: flex; align-items: center; gap: 7px;
      border-bottom: 1px dashed rgba(148, 163, 184, 0.16);
      color: var(--text-primary);
    }
    .rank-col-badge {
      font-family: var(--font-mono); font-size: 10.5px; padding: 1px 7px; border-radius: 5px;
      background: rgba(56,189,248,0.16); color: var(--accent-cyan); border: 1px solid rgba(56,189,248,0.34);
    }
    .rank-col.is-bridge .rank-col-badge {
      background: rgba(232,121,249,0.18); color: #f0abfc; border-color: rgba(232,121,249,0.45);
    }
    .rank-col.is-bridge-out {
      background: rgba(244, 114, 182, 0.06);
      border-color: rgba(244, 114, 182, 0.42);
    }
    .rank-col.is-bridge-out .rank-col-badge {
      background: rgba(244, 114, 182, 0.18); color: #fbcfe8; border-color: rgba(244, 114, 182, 0.48);
    }

    .cat-lane {
      position: absolute; border-radius: 12px;
      border: 1px solid rgba(148, 163, 184, 0.16);
      border-left-width: 5px;
      pointer-events: none;
      box-sizing: border-box;
      overflow: hidden;
    }
    .cat-lane-watermark {
      position: absolute; inset: 0;
      display: flex; align-items: center; justify-content: space-around;
      pointer-events: none; user-select: none; overflow: hidden;
    }
    .cat-lane-wm-text {
      font-weight: 900; letter-spacing: 0.14em; line-height: 1;
      opacity: 0.068; white-space: nowrap; text-transform: uppercase;
    }
    .cat-lane-header {
      position: absolute; top: 14px; left: 12px;
      padding: 10px 12px; border-radius: 10px;
      background: rgba(9, 13, 22, 0.88);
      border: 1px solid rgba(148, 163, 184, 0.28);
      box-shadow: 0 4px 14px rgba(0, 0, 0, 0.36);
      display: flex; flex-direction: column; gap: 4px;
      box-sizing: border-box; pointer-events: none;
    }
    .cat-lane-title {
      display: flex; align-items: center; gap: 7px;
      font-size: 15px; font-weight: 800; line-height: 1.25;
      white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
    }
    .cat-lane-dot {
      width: 10px; height: 10px; border-radius: 50%; flex-shrink: 0;
    }
    .cat-lane-count {
      font-family: var(--font-mono); font-size: 11.5px; color: var(--text-secondary);
      padding-left: 17px;
    }
    .cat-lane-overlay {
      position: absolute; inset: 0; pointer-events: none; z-index: 16; overflow: hidden;
    }
    .cat-lane-sticky-pill {
      position: absolute; left: 12px;
      display: inline-flex; align-items: center; gap: 7px;
      padding: 6px 12px; border-radius: 9px;
      background: rgba(9, 13, 22, 0.84);
      backdrop-filter: blur(8px); -webkit-backdrop-filter: blur(8px);
      border: 1px solid rgba(148, 163, 184, 0.28);
      border-left-width: 4px;
      box-shadow: 0 4px 14px rgba(0, 0, 0, 0.42);
      font-size: 12.5px; font-weight: 800; line-height: 1.2;
      white-space: nowrap; pointer-events: none;
    }
    .cat-lane-sticky-pill .pill-cnt {
      font-family: var(--font-mono); font-size: 10.5px; font-weight: 600;
      color: var(--text-secondary); margin-left: 2px;
    }
    .cat-lane-tag {
      position: absolute; top: 6px; left: 10px; font-size: 10.5px; font-weight: 700;
      padding: 2px 8px; border-radius: 99px; background: rgba(9, 13, 22, 0.82);
      border: 1px solid rgba(148, 163, 184, 0.24); display: inline-flex; align-items: center; gap: 5px;
    }
    .isolated-zone {
      position: absolute; border-radius: 14px;
      border: 1px dashed rgba(148, 163, 184, 0.28);
      background: linear-gradient(180deg, rgba(15, 22, 36, 0.78), rgba(11, 17, 30, 0.65));
      pointer-events: none;
    }
    .isolated-zone-header {
      height: 40px; padding: 0 14px; font-size: 12px; font-weight: 700;
      display: flex; align-items: center; gap: 8px; color: var(--text-secondary);
      border-bottom: 1px dashed rgba(148, 163, 184, 0.18);
    }
    .isolated-zone-badge {
      font-family: var(--font-mono); font-size: 10.5px; padding: 1px 7px; border-radius: 5px;
      background: rgba(148, 163, 184, 0.14); color: #cbd5e1; border: 1px solid rgba(148, 163, 184, 0.3);
    }
    .edge-path { transition: stroke-opacity 0.16s ease, stroke-width 0.16s ease; }

    .area-layer { position: absolute; inset: 0; width: 100%; height: 100%; }
    .dag-node {
      position: absolute; width: 224px; height: 88px; background: var(--bg-card);
      border: 1px solid var(--border-subtle); border-left-width: 4px; border-radius: 9px; padding: 7px 10px 7px 9px;
      cursor: pointer; user-select: none; box-shadow: none;
      contain: layout style; overflow: visible;
      transition: transform 0.14s, border-color 0.14s, opacity 0.16s;
      display: flex; flex-direction: column; justify-content: space-between;
    }
    .dag-node.is-bridge { opacity: 0.72; }
    .dag-node.is-bridge:hover { opacity: 1; }
    .dag-node.area-physics { border-left-color: #38bdf8; }
    .dag-node.area-society { border-left-color: #10b981; }
    .dag-node.area-engineering { border-left-color: #f59e0b; }
    .dag-node.area-ascension { border-left-color: #facc15; }
    .dag-node.is-rare {
      border-color: rgba(168, 85, 247, 0.78);
      border-left: 4px solid #a855f7;
      background: linear-gradient(180deg, rgba(168, 85, 247, 0.22) 0%, rgba(19, 28, 46, 0.96) 44%);
    }
    .dag-node.is-dangerous {
      border-color: rgba(244, 63, 94, 0.88);
      border-left: 4px solid #f43f5e;
      background: linear-gradient(145deg, rgba(244, 63, 94, 0.26) 0%, rgba(36, 13, 24, 0.96) 55%, rgba(19, 24, 38, 0.98) 100%);
    }
    .dag-node:hover { background-color: var(--bg-card-hover); border-color: var(--border-strong); box-shadow: 0 6px 16px rgba(0,0,0,0.42); transform: translateY(-2px); z-index: 25; }
    .dag-node.is-rare:hover { border-color: #c084fc; box-shadow: 0 0 18px rgba(168, 85, 247, 0.42), 0 6px 16px rgba(0,0,0,0.45); }
    .dag-node.is-dangerous:hover { border-color: #fb7185; box-shadow: 0 0 20px rgba(244, 63, 94, 0.48), 0 6px 16px rgba(0,0,0,0.45); }
    .dag-node.dimmed { opacity: 0.16; filter: grayscale(0.45); }
    .dag-node.selected { border-color: #38bdf8 !important; box-shadow: 0 0 0 2px rgba(56,189,248,0.5), 0 8px 24px rgba(56,189,248,0.28); z-index: 30; opacity: 1 !important; filter: none !important; }
    .dag-node.rel-up { border-color: rgba(56,189,248,0.82); opacity: 1 !important; filter: none !important; z-index: 22; }
    .dag-node.rel-or { border-color: rgba(250,204,21,0.88); opacity: 1 !important; filter: none !important; z-index: 22; }
    .dag-node.rel-ap { border-color: rgba(232,121,249,0.88); opacity: 1 !important; filter: none !important; z-index: 22; }
    .dag-node.rel-down { border-color: rgba(249,115,22,0.86); opacity: 1 !important; filter: none !important; z-index: 22; }
    .dag-node.kind-asc { background: linear-gradient(135deg, rgba(250,204,21,0.14), rgba(19,28,46,0.96)); }

    .node-head { display: flex; align-items: center; gap: 9px; min-width: 0; }
    .node-icon {
      width: 40px; height: 40px; flex-shrink: 0; border-radius: 7px;
      border: 1px solid rgba(148, 163, 184, 0.34); background: rgba(9, 13, 22, 0.78);
      object-fit: cover; display: block;
    }
    .dag-node.is-rare .node-icon { border-color: rgba(192, 132, 252, 0.75); }
    .dag-node.is-dangerous .node-icon { border-color: rgba(251, 113, 133, 0.85); }
    .dag-node.is-rare:hover .node-icon, .dag-node.is-rare.selected .node-icon { box-shadow: 0 0 8px rgba(168, 85, 247, 0.35); }
    .dag-node.is-dangerous:hover .node-icon, .dag-node.is-dangerous.selected .node-icon { box-shadow: 0 0 8px rgba(244, 63, 94, 0.4); }
    .node-head-text { min-width: 0; flex: 1; }
    .node-name { font-size: 12.5px; font-weight: 700; color: var(--text-primary); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; line-height: 1.3; }
    .node-eff { font-size: 10.5px; color: #6ee7b7; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; margin-top: 3px; }
    .node-meta { display: flex; justify-content: space-between; align-items: center; font-size: 10px; margin-top: 3px; gap: 6px; }
    .node-tag { font-size: 10px; padding: 1px 6px; border-radius: 4px; font-weight: 600; white-space: nowrap; }

    .pill-top {
      position: absolute; top: -10px; right: 7px; font-size: 9.5px; font-weight: 700; line-height: 1.25; z-index: 4;
      padding: 1px 7px; border-radius: 99px; background: #0b111e; border: 1px solid; pointer-events: none;
    }

    .floating-legend {
      position: absolute; left: 14px; bottom: 14px; background: rgba(15,22,36,0.92); backdrop-filter: blur(8px);
      border: 1px solid var(--border-subtle); border-radius: 10px; padding: 8px 12px;
      display: flex; flex-wrap: wrap; align-items: center; gap: 11px; z-index: 30; font-size: 11px; color: var(--text-secondary);
    }
    .legend-item { display: inline-flex; align-items: center; gap: 5px; }
    .legend-line { width: 16px; height: 3px; border-radius: 2px; }
    .floating-zoom {
      position: absolute; right: 14px; bottom: 14px; display: flex; align-items: center; gap: 4px;
      background: rgba(15,22,36,0.92); border: 1px solid var(--border-subtle); border-radius: 10px; padding: 4px; z-index: 30;
    }
    .zoom-btn { background: transparent; border: none; color: var(--text-secondary); padding: 4px 8px; border-radius: 6px; cursor: pointer; font-size: 12px; font-weight: 600; }
    .zoom-btn:hover { background: rgba(255,255,255,0.08); color: var(--text-primary); }

    /* Right Drawer */
    .detail-drawer {
      width: var(--drawer-width); flex-shrink: 0; background: var(--bg-surface);
      border-left: 1px solid var(--border-subtle); display: flex; flex-direction: column; z-index: 32; overflow: hidden;
    }
    .drawer-header { padding: 13px 16px; border-bottom: 1px solid var(--border-subtle); background: rgba(19,28,46,0.65); }
    .drawer-title-wrap { display: flex; align-items: center; gap: 11px; min-width: 0; }
    .drawer-icon {
      width: 48px; height: 48px; flex-shrink: 0; border-radius: 9px;
      border: 1px solid rgba(148, 163, 184, 0.34); background: rgba(9, 13, 22, 0.78);
      object-fit: cover; display: block;
    }
    .drawer-title { font-size: 15px; font-weight: 700; display: flex; align-items: center; gap: 7px; }
    .drawer-en { font-size: 11px; color: var(--text-muted); font-family: var(--font-mono); margin-top: 2px; }
    .drawer-badges { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 8px; }
    .drawer-body { flex: 1; overflow-y: auto; padding: 13px 16px; display: flex; flex-direction: column; gap: 11px; }

    .section-card { background: var(--bg-card); border: 1px solid var(--border-subtle); border-radius: 10px; padding: 10px 12px; }
    .section-title { font-size: 11px; font-weight: 700; color: var(--text-secondary); letter-spacing: 0.03em; margin-bottom: 8px; display: flex; justify-content: space-between; align-items: center; }

    .effect-card {
      background: linear-gradient(135deg, rgba(16,185,129,0.11), rgba(19,28,46,0.95));
      border: 1px solid rgba(16,185,129,0.35); border-radius: 10px; padding: 10px 12px;
    }
    .effect-pill {
      display: inline-flex; align-items: center; gap: 5px; font-size: 11.5px; font-weight: 600;
      padding: 4px 8px; border-radius: 6px; background: rgba(16,185,129,0.14); color: #a7f3d0;
      border: 1px solid rgba(16,185,129,0.3);
    }
    .unlock-list { display: flex; flex-direction: column; gap: 6px; }
    .unlock-item {
      border-radius: 7px; background: rgba(9, 13, 22, 0.48);
      border: 1px solid var(--border-subtle); overflow: hidden;
      transition: border-color 0.16s ease, background 0.16s ease;
    }
    .unlock-item.has-detail:hover { border-color: rgba(56, 189, 248, 0.36); }
    .unlock-item.is-open { border-color: rgba(56, 189, 248, 0.45); background: rgba(15, 23, 42, 0.72); }
    .unlock-row {
      display: flex; align-items: center; justify-content: space-between; gap: 8px;
      padding: 6px 9px;
    }
    .unlock-item.has-detail .unlock-row { cursor: pointer; user-select: none; }
    .unlock-main { display: flex; align-items: center; gap: 8px; min-width: 0; flex: 1; }
    .unlock-right { display: flex; align-items: center; gap: 6px; flex-shrink: 0; }
    .unlock-chevron {
      font-size: 11px; color: var(--text-muted); line-height: 1;
      transition: transform 0.2s ease, color 0.16s ease; display: inline-block;
    }
    .unlock-item.is-open .unlock-chevron { transform: rotate(180deg); color: #7dd3fc; }
    .unlock-detail-wrap {
      display: grid; grid-template-rows: 0fr; opacity: 0;
      transition: grid-template-rows 0.22s ease, opacity 0.18s ease;
    }
    .unlock-item.is-open .unlock-detail-wrap { grid-template-rows: 1fr; opacity: 1; }
    .unlock-detail-inner { overflow: hidden; }
    .unlock-detail-body {
      padding: 7px 10px 9px; border-top: 1px solid rgba(148, 163, 184, 0.14);
      display: flex; flex-direction: column; gap: 6px; background: rgba(7, 11, 20, 0.42);
    }
    .unlock-stats { display: flex; flex-wrap: wrap; gap: 5px; }
    .unlock-stat-pill {
      font-size: 10.5px; font-weight: 600; padding: 2px 7px; border-radius: 5px;
      background: rgba(56, 189, 248, 0.12); color: #bae6fd;
      border: 1px solid rgba(56, 189, 248, 0.26);
    }
    .unlock-effects { display: flex; flex-direction: column; gap: 3px; }
    .unlock-eff-line { font-size: 11px; color: #a7f3d0; line-height: 1.4; }
    .unlock-desc { font-size: 11px; color: var(--text-secondary); line-height: 1.45; }
    .unlock-icon {
      width: 22px; height: 22px; flex-shrink: 0; border-radius: 4px;
      border: 1px solid rgba(148, 163, 184, 0.24); background: rgba(9, 13, 22, 0.72);
      object-fit: cover; display: block;
    }
    .unlock-name { font-size: 12px; font-weight: 600; color: var(--text-primary); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
    .unlock-sub { font-size: 10.5px; color: var(--text-muted); font-family: var(--font-mono); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }

    .kpi-grid { display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px; }
    .kpi-box { background: rgba(9,13,22,0.55); border: 1px solid var(--border-subtle); border-radius: 8px; padding: 7px 8px; }
    .kpi-label { font-size: 10px; color: var(--text-muted); }
    .kpi-val { font-size: 13px; font-weight: 700; font-family: var(--font-mono); margin-top: 2px; }

    .action-row { display: flex; gap: 7px; flex-wrap: wrap; }
    .btn-primary {
      flex: 1; padding: 7px 10px; border-radius: 8px; border: 1px solid rgba(168,85,247,0.55);
      background: rgba(168,85,247,0.16); color: #e9d5ff; font-size: 12px; font-weight: 600; cursor: pointer;
    }
    .btn-primary:hover { background: rgba(168,85,247,0.28); }

    .link-list { display: flex; flex-direction: column; gap: 6px; }
    .link-row {
      display: flex; justify-content: space-between; align-items: center; gap: 8px;
      padding: 7px 9px; border-radius: 7px; background: rgba(9,13,22,0.45); border: 1px solid var(--border-subtle); cursor: pointer;
      transition: background 0.14s, border-color 0.14s;
    }
    .link-row:hover { background: rgba(56,189,248,0.1); border-color: rgba(56,189,248,0.35); }
    .link-main { display: flex; align-items: center; gap: 8px; min-width: 0; flex: 1; }
    .link-icon {
      width: 24px; height: 24px; flex-shrink: 0; border-radius: 5px;
      border: 1px solid rgba(148, 163, 184, 0.28); background: rgba(9, 13, 22, 0.72);
      object-fit: cover; display: block;
    }
    .link-title { font-size: 12px; font-weight: 600; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
    .link-note { font-size: 10.5px; color: var(--text-secondary); margin-top: 2px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
    .link-jump-btn {
      font-size: 10px; font-weight: 600; padding: 2px 6px; border-radius: 5px; flex-shrink: 0;
      border: 1px solid rgba(56,189,248,0.34); background: rgba(56,189,248,0.1); color: #7dd3fc;
      white-space: nowrap; transition: background 0.14s, border-color 0.14s;
    }
    .link-row:hover .link-jump-btn {
      background: rgba(56,189,248,0.22); border-color: rgba(56,189,248,0.65); color: #e0f2fe;
    }
    .edge-jump-pill.bridge-area-pill {
      background: rgba(244, 114, 182, 0.18);
      border-color: rgba(244, 114, 182, 0.78);
      color: #fdf2f8;
      box-shadow: 0 4px 14px rgba(0, 0, 0, 0.58), 0 0 10px rgba(244, 114, 182, 0.28);
      font-weight: 700;
      z-index: 40;
    }
    .edge-jump-pill.bridge-area-pill:hover {
      background: rgba(244, 114, 182, 0.34);
      border-color: #f9a8d4;
      color: #fff;
    }
    .site-nav {
      display: flex; align-items: center; justify-content: space-between; gap: 12px;
      padding: 6px 16px; background: rgba(9,13,22,0.92);
      border-bottom: 1px solid var(--border-subtle); flex-shrink: 0;
    }
    .site-nav-links { display: flex; align-items: center; gap: 8px; }
    .nav-pill {
      display: inline-flex; align-items: center; gap: 5px;
      padding: 4px 10px; border-radius: 99px; text-decoration: none;
      font-size: 11.5px; font-weight: 600; color: var(--text-secondary);
      border: 1px solid rgba(148,163,184,0.22); background: rgba(15,23,42,0.65);
      transition: all 0.15s ease;
    }
    .nav-pill:hover { color: #fff; border-color: rgba(56,189,248,0.55); background: rgba(56,189,248,0.12); }
    .nav-pill.active { color: #e0f2fe; border-color: rgba(56,189,248,0.6); background: rgba(56,189,248,0.18); }
    .site-nav-right { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
    .lang-select {
      appearance: none; -webkit-appearance: none;
      padding: 5px 24px 5px 10px; border-radius: 99px;
      border: 1px solid rgba(56,189,248,0.34); background-color: rgba(15,23,42,0.85);
      background-image: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='10' height='6' viewBox='0 0 10 6'%3E%3Cpath d='M1 1l4 4 4-4' stroke='%2394a3b8' stroke-width='1.5' fill='none' stroke-linecap='round'/%3E%3C/svg%3E");
      background-repeat: no-repeat; background-position: right 9px center;
      color: var(--text); font-size: 11px; font-weight: 700; cursor: pointer;
      transition: all 0.16s ease; outline: none; max-width: 140px;
    }
    .lang-select:hover, .lang-select:focus {
      border-color: rgba(56,189,248,0.78); background-color: rgba(30,41,59,0.95);
    }
    .lang-select option { background: #0f172a; color: #f1f5f9; }
    .mod-mutex-hint {
      display: inline-block; margin-top: 3px; font-size: 10px; font-weight: 600;
      padding: 0px 6px; border-radius: 99px;
      background: rgba(168,85,247,0.13); color: #d8b4fe; border: 1px solid rgba(168,85,247,0.30);
    }

    .or-box { border: 1px dashed rgba(250,204,21,0.45); border-radius: 8px; padding: 8px; background: rgba(250,204,21,0.04); display: flex; flex-direction: column; gap: 5px; margin-bottom: 7px; }
    .ast-code {
      background: #070b13; border: 1px solid var(--border-subtle); border-radius: 7px;
      padding: 8px 10px; font-family: var(--font-mono); font-size: 11px; color: #cbd5e1;
      white-space: pre-wrap; word-break: break-word; max-height: 180px; overflow-y: auto;
    }
    .mod-item {
      display: flex; align-items: flex-start; justify-content: space-between; gap: 8px;
      padding: 6px 8px; border-radius: 7px; background: rgba(9,13,22,0.45); border: 1px solid var(--border-subtle); font-size: 11px;
      text-decoration: none;
    }
    .mod-item label { display: flex; align-items: flex-start; gap: 7px; cursor: pointer; flex: 1; color: var(--text-secondary); min-width: 0; text-decoration: none; }
    .mod-item label input[type="checkbox"] { margin-top: 2px; flex-shrink: 0; }
    .mod-item .mod-cond-wrap { flex: 1; min-width: 0; line-height: 1.5; text-decoration: none; }

    /* Structured Condition Tree in Drawer */
    .cond-inline { color: var(--text-primary); line-height: 1.5; word-break: break-word; text-decoration: none; }
    .cond-group { display: flex; flex-direction: column; gap: 4px; margin-top: 2px; }
    .cond-head { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
    .cond-badge {
      display: inline-flex; align-items: center; padding: 1px 7px; border-radius: 99px;
      font-size: 10.5px; font-weight: 700; letter-spacing: 0.02em; line-height: 1.55;
      border: 1px solid transparent; flex-shrink: 0;
    }
    .cond-badge.op-nor, .cond-badge.op-not { background: rgba(244,63,94,0.16); color: #fda4af; border-color: rgba(244,63,94,0.36); }
    .cond-badge.op-nand { background: rgba(251,146,60,0.16); color: #fdba74; border-color: rgba(251,146,60,0.38); }
    .cond-badge.op-or { background: rgba(250,204,21,0.15); color: #fef08a; border-color: rgba(250,204,21,0.38); }
    .cond-badge.op-and { background: rgba(56,189,248,0.14); color: #bae6fd; border-color: rgba(56,189,248,0.32); }
    .cond-badge.op-scope { background: rgba(129,140,248,0.16); color: #c7d2fe; border-color: rgba(129,140,248,0.36); }
    .cond-list {
      list-style: none; margin: 1px 0 0 4px; padding-left: 11px;
      border-left: 1.5px solid rgba(148,163,184,0.28);
      display: flex; flex-direction: column; gap: 4px;
    }
    .cond-list > li { position: relative; color: var(--text-primary); font-size: 11.5px; line-height: 1.5; padding-left: 10px; }
    .cond-list > li::before {
      content: ""; position: absolute; left: 0; top: 7px; width: 4.5px; height: 4.5px;
      border-radius: 50%; background: rgba(148,163,184,0.68);
    }
    .cond-box { margin-bottom: 7px; padding: 7px 9px; border-radius: 8px; background: rgba(9,13,22,0.46); border: 1px solid var(--border-subtle); font-size: 11.5px; }
    .cond-box-title { font-size: 11px; font-weight: 700; margin-bottom: 4px; display: flex; align-items: center; gap: 5px; }
    .cond-box.zlock { background: rgba(244,63,94,0.09); border-color: rgba(244,63,94,0.32); }

    /* Instant Boot Loader Overlay (<16ms First Paint) */
    .boot-loader {
      position: fixed; inset: 0; z-index: 9999;
      background: radial-gradient(circle at 50% 35%, #111c33 0%, #090d16 68%);
      display: flex; align-items: center; justify-content: center; padding: 20px;
      opacity: 1; transition: opacity 0.28s ease;
    }
    .boot-loader.fade-out { opacity: 0; pointer-events: none; }
    .boot-loader.hidden { display: none; }
    .boot-card {
      width: min(420px, 92vw); padding: 24px 26px; border-radius: 14px;
      background: rgba(15, 22, 36, 0.92); border: 1px solid rgba(56, 189, 248, 0.28);
      box-shadow: 0 20px 54px rgba(0, 0, 0, 0.65), 0 0 28px rgba(56, 189, 248, 0.10);
      display: flex; flex-direction: column; gap: 14px;
    }
    .boot-head { display: flex; align-items: center; gap: 12px; }
    .boot-emblem {
      width: 38px; height: 38px; border-radius: 10px; flex-shrink: 0;
      background: linear-gradient(135deg, rgba(56,189,248,0.24), rgba(99,102,241,0.28));
      border: 1px solid rgba(56,189,248,0.45);
      display: flex; align-items: center; justify-content: center;
      font-size: 18px; color: #7dd3fc; animation: bootPulse 1.6s ease-in-out infinite;
    }
    @keyframes bootPulse {
      0%, 100% { box-shadow: 0 0 8px rgba(56,189,248,0.22); transform: scale(1); }
      50% { box-shadow: 0 0 18px rgba(56,189,248,0.48); transform: scale(1.04); }
    }
    .boot-title { font-size: 14px; font-weight: 700; color: #f1f5f9; letter-spacing: 0.01em; }
    .boot-sub { font-size: 11px; color: #94a3b8; margin-top: 2px; }
    .boot-track {
      width: 100%; height: 7px; border-radius: 99px; overflow: hidden;
      background: rgba(148, 163, 184, 0.14); border: 1px solid rgba(148, 163, 184, 0.18);
    }
    .boot-fill {
      height: 100%; width: 12%; border-radius: 99px;
      background: linear-gradient(90deg, #0284c7, #38bdf8, #818cf8);
      box-shadow: 0 0 12px rgba(56, 189, 248, 0.55);
      transition: width 0.24s cubic-bezier(0.22, 1, 0.36, 1);
    }
    .boot-meta {
      display: flex; align-items: center; justify-content: space-between; gap: 10px;
      font-size: 11.5px; color: #cbd5e1;
    }
    .boot-pct { font-family: var(--font-mono); font-weight: 700; color: #7dd3fc; }

    /* Top Ultra-Slim Tab Switch Progress Bar */
    .switch-progress {
      position: fixed; top: 0; left: 0; right: 0; height: 2.5px; z-index: 95;
      pointer-events: none; opacity: 0; transition: opacity 0.22s ease;
    }
    .switch-progress.active { opacity: 1; }
    .switch-progress-fill {
      height: 100%; width: 0%;
      background: linear-gradient(90deg, #38bdf8, #818cf8, #f59e0b);
      box-shadow: 0 0 10px rgba(56, 189, 248, 0.7);
      transition: width 0.18s cubic-bezier(0.22, 1, 0.36, 1);
    }

    .modal-backdrop { position: fixed; inset: 0; background: rgba(2,6,23,0.72); backdrop-filter: blur(4px); display: none; align-items: center; justify-content: center; z-index: 100; padding: 20px; }
    .modal-backdrop.open { display: flex; }
    .modal-card { width: min(820px, 100%); max-height: 82vh; background: var(--bg-surface); border: 1px solid var(--border-strong); border-radius: 14px; display: flex; flex-direction: column; overflow: hidden; }
    .modal-head { padding: 12px 16px; border-bottom: 1px solid var(--border-subtle); display: flex; justify-content: space-between; align-items: center; }
    .modal-body { flex: 1; overflow: auto; padding: 12px 16px; background: #070b13; font-family: var(--font-mono); font-size: 11.5px; color: #cbd5e1; white-space: pre-wrap; }

    @media (max-width: 960px) {
      .workspace { flex-direction: column; }
      .detail-drawer { width: 100%; height: 48%; border-left: none; border-top: 1px solid var(--border-subtle); }
      .floating-legend { display: none; }
    }
  </style>
</head>
<body>
  <div class="boot-loader" id="bootLoader" role="status" aria-live="polite">
    <div class="boot-card">
      <div class="boot-head">
        <div class="boot-emblem">★</div>
        <div>
          <div class="boot-title" id="bootTitle">Stellaris 科技树与飞升传导图谱</div>
          <div class="boot-sub" id="bootSub">正在初始化原版科技拓扑与双语词典</div>
        </div>
      </div>
      <div class="boot-track"><div class="boot-fill" id="bootBarFill" style="width:12%;"></div></div>
      <div class="boot-meta">
        <span id="bootStage">正在载入科技树数据...</span>
        <span class="boot-pct" id="bootPct">12%</span>
      </div>
    </div>
  </div>
  <div class="switch-progress" id="switchProgressBar"><div class="switch-progress-fill" id="switchProgressFill"></div></div>
  <div class="app-shell">
    <nav class="site-nav">
      <div class="site-nav-links">
        <a class="nav-pill active" id="navTechLink" href="./index.html">★ Stellaris Tech Tree</a>
      </div>
      <div class="site-nav-right">
        <span id="navSubtitle" style="font-family:var(--font-mono);font-size:11px;color:var(--text-muted);">原版脚本自动解析 · 支持离线打开</span>
        <select class="lang-select" id="langSelect" aria-label="Language"></select>
      </div>
    </nav>
    <header class="top-header">
      <div class="brand-group">
        <div class="brand-logo">★</div>
        <div>
          <div class="brand-title" id="brandTitle">Stellaris v4.6.1 · 完整科技树与飞升传导图谱</div>
          <div class="brand-sub" id="metaSubtitle"></div>
        </div>
      </div>

      <div class="view-tabs" id="viewTabs">
        <button class="tab-btn active-eng" id="tabEng" data-area="engineering" type="button">⚙️ 工程学完整树</button>
        <button class="tab-btn" id="tabPhy" data-area="physics" type="button">⚛️ 物理学完整树</button>
        <button class="tab-btn" id="tabSoc" data-area="society" type="button">🧬 社会学完整树</button>
        <button class="tab-btn" id="tabAsc" data-area="ascension" type="button">⭐ 飞升与前置树</button>
      </div>

      <div class="header-actions">
        <button class="btn-ghost" id="btnToggleFocusOnly" type="button">🎯 仅看当前传导子图</button>
        <div class="search-wrap">
          <span class="search-icon">⌕</span>
          <input id="searchInput" class="search-input" type="text" placeholder="搜全部科技/飞升/效果..." autocomplete="off" />
          <div class="search-dropdown" id="searchDropdown"></div>
        </div>
        <button class="btn-ghost" id="btnClearSel" type="button">清除高亮</button>
        <button class="btn-ghost" id="btnOpenJson" type="button">JSON</button>
      </div>
    </header>

    <div class="sub-toolbar">
      <div class="bar-group" id="catFilterBar"></div>
      <div class="bar-group" id="landmarkBar"></div>
    </div>

    <main class="workspace">
      <section class="canvas-viewport" id="canvasViewport">
        <div class="canvas-world" id="canvasWorld">
          <svg style="position:absolute;width:0;height:0;overflow:hidden;pointer-events:none;" aria-hidden="true"><defs><filter id="edgeGlow" x="-25%" y="-25%" width="150%" height="150%"><feGaussianBlur stdDeviation="2.4" result="blur"/><feMerge><feMergeNode in="blur"/><feMergeNode in="SourceGraphic"/></feMerge></filter></defs></svg>
          <div id="areaLayersHost">
            <div class="area-layer" id="layer-engineering" data-layer-area="engineering">
              <svg class="edges-svg" data-role="edges"></svg>
              <div data-role="zones"></div>
              <div data-role="tiers"></div>
              <div data-role="nodes"></div>
            </div>
            <div class="area-layer" id="layer-physics" data-layer-area="physics" style="display:none;">
              <svg class="edges-svg" data-role="edges"></svg>
              <div data-role="zones"></div>
              <div data-role="tiers"></div>
              <div data-role="nodes"></div>
            </div>
            <div class="area-layer" id="layer-society" data-layer-area="society" style="display:none;">
              <svg class="edges-svg" data-role="edges"></svg>
              <div data-role="zones"></div>
              <div data-role="tiers"></div>
              <div data-role="nodes"></div>
            </div>
            <div class="area-layer" id="layer-dynamic" data-layer-area="dynamic" style="display:none;">
              <svg class="edges-svg" data-role="edges"></svg>
              <div data-role="zones"></div>
              <div data-role="tiers"></div>
              <div data-role="nodes"></div>
            </div>
          </div>
          <div class="edge-jump-layer" id="edgeJumpLayer"></div>
        </div>
        <div class="floating-return-bar" id="floatingReturnBar" aria-live="polite"></div>
        <div class="cat-lane-overlay" id="catLaneOverlay"></div>
        <div class="floating-legend" id="floatingLegend">
          <span class="legend-item"><span class="legend-line" style="background:#38bdf8;"></span><span data-i18n="legendOrtho">主干直角折线</span></span>
          <span class="legend-item"><span class="legend-line" style="background:linear-gradient(90deg,#38bdf8,#f97316);"></span><span data-i18n="legendGlow">悬停/选中发光曲线</span></span>
          <span class="legend-item"><span class="legend-line" style="background:transparent;border-top:2.5px dashed #facc15;height:0;"></span><span data-i18n="legendOr">OR 任选虚线</span></span>
          <span class="legend-item"><span class="legend-line" style="background:#f472b6;"></span><span data-i18n="legendCross">跨学科曲线</span></span>
          <span class="legend-item"><span class="legend-line" style="background:transparent;border-top:2.5px dashed #e879f9;height:0;"></span><span data-i18n="legendApBoost">飞升加权</span></span>
          <span class="legend-item"><span class="legend-line" style="background:#a855f7;"></span><span data-i18n="legendRare">稀有科技</span></span>
          <span class="legend-item"><span class="legend-line" style="background:#f43f5e;"></span><span data-i18n="legendDangerous">危险科技</span></span>
        </div>
        <div class="floating-zoom">
          <button class="zoom-btn" id="btnZoomOut" type="button">−</button>
          <span id="zoomPct" style="font-family:var(--font-mono);font-size:11px;color:var(--text-secondary);min-width:40px;text-align:center;">100%</span>
          <button class="zoom-btn" id="btnZoomIn" type="button">+</button>
          <button class="zoom-btn" id="btnCenterSel" type="button">定位选中</button>
          <button class="zoom-btn" id="btnFitScreen" type="button">适应全树</button>
        </div>
      </section>

      <aside class="detail-drawer" id="detailDrawer"></aside>
    </main>
  </div>

  <div class="modal-backdrop" id="jsonModal">
    <div class="modal-card">
      <div class="modal-head">
        <strong style="font-size:13px;" id="jsonModalTitle">解析脚本原始提取 JSON</strong>
        <button class="btn-ghost" id="btnCloseJson" type="button">✕ 关闭</button>
      </div>
      <pre class="modal-body" id="jsonModalBody"></pre>
    </div>
  </div>

  <script>
    const DB = __EMBEDDED_JSON__;
    const ICON_BASE = (DB.meta && DB.meta.icon_base) || '../../data/stellaris/icons/';
    const ICON_DIMS = { 'node-icon': [40, 40], 'drawer-icon': [48, 48], 'unlock-icon': [22, 22], 'link-icon': [24, 24] };
    let ICONS_AVAILABLE = true;
    function probeIconsAvailable() {
      const sample = (DB.nodes || []).find(n => n && n.icon);
      if (!sample || !sample.icon) {
        ICONS_AVAILABLE = false;
        return Promise.resolve(false);
      }
      if (typeof Image === 'undefined') {
        ICONS_AVAILABLE = true;
        return Promise.resolve(true);
      }
      return new Promise(resolve => {
        let settled = false;
        const finish = ok => {
          if (settled) return;
          settled = true;
          ICONS_AVAILABLE = Boolean(ok);
          resolve(ICONS_AVAILABLE);
        };
        const timer = setTimeout(() => finish(false), 1200);
        try {
          const img = new Image();
          img.onload = () => { clearTimeout(timer); finish(true); };
          img.onerror = () => { clearTimeout(timer); finish(false); };
          img.decoding = 'async';
          img.src = ICON_BASE + sample.icon;
        } catch {
          clearTimeout(timer);
          finish(false);
        }
      });
    }
    function iconImgHtml(rel, cls) {
      if (!rel || !ICONS_AVAILABLE) return '';
      const src = ICON_BASE + rel;
      const dims = ICON_DIMS[cls] || [40, 40];
      return `<img class="${cls}" src="${src}" alt="" width="${dims[0]}" height="${dims[1]}" loading="lazy" decoding="async" onerror="this.style.display='none'" />`;
    }

    const LANG_STORAGE_KEY = 'stellaris_lang_v1';
    const LANG_MANIFEST = (DB && Array.isArray(DB.langManifest) && DB.langManifest.length)
      ? DB.langManifest
      : [{ code: 'en', label: 'English', htmlLang: 'en', file: './langs/lang_en.js', prefixes: ['en'] }];
    const LANG_BY_CODE = new Map(LANG_MANIFEST.map(m => [m.code, m]));
    const LANG_LOAD_PROMISES = new Map();
    const LANG_DETAIL_PROMISES = new Map();

    const BOOT_UI_FALLBACK = {
      pageTitle: 'Stellaris Interactive Tech Tree & Ascension Perks',
      bootTitle: 'Loading Stellaris Tech Tree...',
      bootSub: 'Preparing language pack and layout',
      bootLoad: 'Loading language pack...',
      bootIndex: 'Building dependency graph...',
      bootLayout: 'Computing tech tree layout...',
      bootEdges: 'Rendering prerequisite links...',
      bootDone: 'Ready',
      bootFallbackDone: 'Loaded',
      zoneTierTitle: 'Tier {t}',
      edgeAnd: 'AND Prerequisite',
      edgeOr: 'OR Prerequisite',
      edgeApPot: 'Ascension Perk Hard Unlock',
      edgeApBoost: 'Ascension Perk Weight Boost',
    };
    let CURRENT_UI = Object.assign({}, BOOT_UI_FALLBACK);

    function normalizeLang(raw) {
      if (!raw) return null;
      const s = String(raw).trim().toLowerCase();
      if (LANG_BY_CODE.has(raw)) return raw;
      for (const m of LANG_MANIFEST) {
        if (m.code.toLowerCase() === s) return m.code;
        if (m.htmlLang && m.htmlLang.toLowerCase() === s) return m.code;
      }
      for (const m of LANG_MANIFEST) {
        const prefixes = Array.isArray(m.prefixes) ? m.prefixes : [m.code.toLowerCase()];
        for (const pref of prefixes) {
          if (s === pref || s.startsWith(pref + '-') || s.startsWith(pref + '_')) return m.code;
        }
      }
      return null;
    }

    function detectInitialLang() {
      try {
        const params = new URLSearchParams(window.location.search || '');
        const qLang = normalizeLang(params.get('lang'));
        if (qLang) return qLang;
      } catch {}
      try {
        const saved = normalizeLang(localStorage.getItem(LANG_STORAGE_KEY));
        if (saved) return saved;
      } catch {}
      try {
        const langs = (typeof navigator !== 'undefined' && Array.isArray(navigator.languages) && navigator.languages.length)
          ? navigator.languages
          : [typeof navigator !== 'undefined' ? (navigator.language || navigator.userLanguage || '') : ''];
        for (const l of langs) {
          const matched = normalizeLang(l);
          if (matched) return matched;
        }
      } catch {}
      return LANG_BY_CODE.has('en') ? 'en' : LANG_MANIFEST[0].code;
    }

    function getLoadedLangPack(code) {
      if (typeof window === 'undefined' || !window.__STELLARIS_LANGS__) return null;
      return window.__STELLARIS_LANGS__[code] || null;
    }

    function getLoadedLangDetailPack(code) {
      if (typeof window === 'undefined' || !window.__STELLARIS_LANG_DETAILS__) return null;
      return window.__STELLARIS_LANG_DETAILS__[code] || null;
    }

    function loadLangDetailPack(code) {
      const target = LANG_BY_CODE.has(code) ? code : (LANG_BY_CODE.has('en') ? 'en' : LANG_MANIFEST[0].code);
      const cached = getLoadedLangDetailPack(target);
      if (cached) return Promise.resolve(cached);
      if (LANG_DETAIL_PROMISES.has(target)) return LANG_DETAIL_PROMISES.get(target);
      const entry = LANG_BY_CODE.get(target);
      const srcUrl = (entry && entry.detailFile) ? entry.detailFile : `./langs/lang_${target}_detail.js`;
      const p = new Promise((resolve) => {
        if (typeof document === 'undefined') { resolve(null); return; }
        const script = document.createElement('script');
        script.src = srcUrl;
        script.async = true;
        script.onload = () => resolve(getLoadedLangDetailPack(target) || null);
        script.onerror = () => { LANG_DETAIL_PROMISES.delete(target); resolve(null); };
        document.head.appendChild(script);
      });
      LANG_DETAIL_PROMISES.set(target, p);
      return p;
    }

    function applyNodeDetailLanguage(lang) {
      const dpack = getLoadedLangDetailPack(lang);
      if (!dpack) return false;
      COND_LOC = (dpack.condLoc && typeof dpack.condLoc === 'object') ? dpack.condLoc : COND_LOC;
      COND_LOC_LOWER = {};
      for (const [k, v] of Object.entries(COND_LOC)) {
        if (v) COND_LOC_LOWER[k.toLowerCase()] = v;
      }
      const dNodes = dpack.nodes || {};
      (DB.nodes || []).forEach(n => {
        const dn = dNodes[n.id];
        if (!dn) return;
        if (dn.desc) n.desc = dn.desc;
        if (Array.isArray(dn.eff)) n.eff = dn.eff;
        if (Array.isArray(n.blds) && dn.blds) {
          n.blds.forEach(b => {
            const db = dn.blds[b.id];
            if (!db) return;
            if (db.name) b.name = db.name;
            b.desc = db.desc || '';
            b.stats = db.stats || '';
            b.effects = db.effects || '';
            b.upkeep = Array.isArray(db.upkeep) ? db.upkeep : [];
            b.produces = Array.isArray(db.produces) ? db.produces : [];
          });
        }
        if (Array.isArray(n.unlocks) && dn.unlocks) {
          n.unlocks.forEach(u => {
            const du = dn.unlocks[u.id];
            if (!du) return;
            if (du.name) u.name = du.name;
            if (du.type) u.type = du.type;
            u.desc = du.desc || '';
            u.stats = du.stats || '';
            u.effects = du.effects || '';
          });
        }
      });
      return true;
    }

    function ensureLangDetailsLoaded(lang) {
      const target = lang || state.lang;
      if (getLoadedLangDetailPack(target)) {
        applyNodeDetailLanguage(target);
        return Promise.resolve(true);
      }
      return loadLangDetailPack(target).then(dp => {
        if (!dp || state.lang !== target) return false;
        applyNodeDetailLanguage(target);
        renderDrawer();
        return true;
      });
    }

    function loadLangPack(code) {
      const target = LANG_BY_CODE.has(code) ? code : (LANG_BY_CODE.has('en') ? 'en' : LANG_MANIFEST[0].code);
      const cached = getLoadedLangPack(target);
      if (cached) return Promise.resolve(cached);
      if (LANG_LOAD_PROMISES.has(target)) return LANG_LOAD_PROMISES.get(target);
      const entry = LANG_BY_CODE.get(target);
      const srcUrl = (entry && entry.file) ? entry.file : `./langs/lang_${target}.js`;
      const p = new Promise((resolve, reject) => {
        if (typeof document === 'undefined') {
          resolve(null);
          return;
        }
        const script = document.createElement('script');
        script.src = srcUrl;
        script.async = true;
        script.onload = () => {
          const loaded = getLoadedLangPack(target);
          resolve(loaded || null);
        };
        script.onerror = () => {
          LANG_LOAD_PROMISES.delete(target);
          reject(new Error('Failed to load language pack: ' + srcUrl));
        };
        document.head.appendChild(script);
      });
      LANG_LOAD_PROMISES.set(target, p);
      return p;
    }

    function t(key, vars) {
      let str = CURRENT_UI[key] !== undefined ? CURRENT_UI[key] : (BOOT_UI_FALLBACK[key] || key);
      if (vars && typeof vars === 'object') {
        for (const [k, v] of Object.entries(vars)) {
          str = str.replaceAll(`{${k}}`, String(v));
        }
      }
      return str;
    }

    const AREA_META = {
      physics:     { label: 'Physics', color: '#38bdf8', bg: 'rgba(56,189,248,0.16)' },
      society:     { label: 'Society', color: '#10b981', bg: 'rgba(16,185,129,0.16)' },
      engineering: { label: 'Engineering', color: '#f59e0b', bg: 'rgba(245,158,11,0.16)' },
      ascension:   { label: 'Ascension', color: '#facc15', bg: 'rgba(250,204,21,0.18)' }
    };
    function getAreaLabel(areaKey) {
      const am = AREA_META[areaKey] || AREA_META.engineering;
      return am.label;
    }
    function formatEdgeNote(e) {
      if (!e) return '';
      if (e.relation === 'prereq_and') {
        if (e.note && e.note.includes('potential')) return t('edgeApPot');
        return t('edgeAnd');
      }
      if (e.relation === 'prereq_or') return t('edgeOr');
      if (e.relation === 'ap_boost') {
        const m = String(e.note || '').match(/×([^)]+)/);
        return m ? `${t('edgeApBoost')} (×${m[1]})` : t('edgeApBoost');
      }
      return e.note || '';
    }

    const CAT_COLORS = {
      particles: '#38bdf8', field_manipulation: '#818cf8', computing: '#22d3ee',
      biology: '#34d399', military_theory: '#f87171', new_worlds: '#4ade80', statecraft: '#a78bfa', psionics: '#e879f9', archaeostudies: '#fbbf24',
      industry: '#fb923c', materials: '#f59e0b', propulsion: '#f43f5e', voidcraft: '#60a5fa',
      ascension_perk: '#facc15'
    };
    const FALLBACK_CAT_PALETTE = ['#38bdf8', '#34d399', '#fbbf24', '#a78bfa', '#fb7185', '#2dd4bf', '#f97316', '#818cf8'];
    function getCategoryColor(catKey, areaFallback) {
      if (catKey && CAT_COLORS[catKey]) return CAT_COLORS[catKey];
      if (catKey) {
        let h = 0;
        for (let i = 0; i < catKey.length; i++) h = ((h * 31) + catKey.charCodeAt(i)) >>> 0;
        return FALLBACK_CAT_PALETTE[h % FALLBACK_CAT_PALETTE.length];
      }
      return (AREA_META[areaFallback] && AREA_META[areaFallback].color) || '#38bdf8';
    }
    function hexToRgba(hex, alpha) {
      if (!hex || typeof hex !== 'string' || !hex.startsWith('#')) return `rgba(56,189,248,${alpha})`;
      const clean = hex.slice(1);
      const full = clean.length === 3 ? clean.split('').map(c => c + c).join('') : clean;
      if (full.length !== 6) return `rgba(56,189,248,${alpha})`;
      const r = parseInt(full.slice(0, 2), 16);
      const g = parseInt(full.slice(2, 4), 16);
      const b = parseInt(full.slice(4, 6), 16);
      return `rgba(${r},${g},${b},${alpha})`;
    }

    const NODE_MAP = new Map();
    const IN_EDGES = new Map();
    const OUT_EDGES = new Map();
    let COND_LOC = {};
    let COND_LOC_LOWER = {};
    const LAYOUT_CACHE = new Map();
    const PERF_STATS = { layoutCacheHits: 0, layoutCacheMisses: 0, layerReuseHits: 0, layerBuilds: 0, idlePrerenders: 0 };
    const KEEP_ALIVE_AREAS = ['engineering', 'physics', 'society'];
    const ALL_LAYER_KEYS = ['engineering', 'physics', 'society', 'dynamic'];
    const AREA_LAYER_STATE = {
      engineering: { cacheKey: null, dirty: true, layout: null, buildCount: 0 },
      physics:     { cacheKey: null, dirty: true, layout: null, buildCount: 0 },
      society:     { cacheKey: null, dirty: true, layout: null, buildCount: 0 },
      dynamic:     { cacheKey: null, dirty: true, layout: null, buildCount: 0 },
    };
    let _idlePrerenderGen = 0;

    const SHARED_KEY = 'stellaris_shared_state_v1';
    function loadSharedState() {
      try { return JSON.parse(localStorage.getItem(SHARED_KEY) || '{}') || {}; } catch { return {}; }
    }
    function saveSharedState(patch) {
      try {
        const cur = loadSharedState();
        localStorage.setItem(SHARED_KEY, JSON.stringify({ ...cur, ...patch }));
      } catch {}
    }
    const _sh = loadSharedState();
    const state = {
      lang: detectInitialLang(), // 'zh' | 'en'
      area: 'engineering', // 'engineering' | 'physics' | 'society' | 'ascension'
      empireMode: _sh.empireMode || 'settled', // 'settled' | 'nomadic' | 'all'
      shipMode: _sh.shipMode || 'all',         // 'all' | 'mech' | 'bio'
      catFilter: 'all',
      focusOnly: false,
      selectedId: null,
      lastAnchorId: null,
      hoveredId: null,
      activeModIdx: new Set(),
      _i18nInitialized: false,
      expandedUnlocks: new Set(),
      transform: { x: 40, y: 20, scale: 0.72 },
      isPanning: false,
      panStart: { x: 0, y: 0 },
      panAnimRaf: null,
      navStack: [],
      nodePositions: {},
      visibleIds: new Set(),
      visibleEdges: [],
      bridgeIds: new Set(),
      bridgeInIds: new Set(),
      bridgeOutIds: new Set(),
      worldBounds: { width: 1600, height: 950 }
    };

    const $ = id => document.getElementById(id);

    function getActiveLayerKey() {
      if (!state.focusOnly && state.catFilter === 'all' && KEEP_ALIVE_AREAS.includes(state.area)) {
        return state.area;
      }
      return 'dynamic';
    }

    function getLayerParts(layerKey) {
      const root = $(`layer-${layerKey}`);
      if (!root) return { root: null, svg: null, zonesEl: null, tiersEl: null, nodesEl: null };
      return {
        root,
        svg: root.querySelector('[data-role="edges"]'),
        zonesEl: root.querySelector('[data-role="zones"]'),
        tiersEl: root.querySelector('[data-role="tiers"]'),
        nodesEl: root.querySelector('[data-role="nodes"]'),
      };
    }

    function showOnlyLayer(activeKey) {
      for (const k of ALL_LAYER_KEYS) {
        const el = $(`layer-${k}`);
        if (el) el.style.display = (k === activeKey) ? 'block' : 'none';
      }
    }

    function invalidateAreaLayers(exceptKey = null) {
      _idlePrerenderGen++;
      LAYOUT_CACHE.clear();
      for (const k of ALL_LAYER_KEYS) {
        if (k === exceptKey) continue;
        AREA_LAYER_STATE[k].dirty = true;
        AREA_LAYER_STATE[k].cacheKey = null;
        AREA_LAYER_STATE[k].layout = null;
      }
    }

    function populateLangSelect() {
      const sel = $('langSelect');
      if (!sel) return;
      if (!sel.options.length) {
        LANG_MANIFEST.forEach(m => {
          const opt = document.createElement('option');
          opt.value = m.code;
          opt.textContent = m.label;
          sel.appendChild(opt);
        });
      }
      sel.value = state.lang;
    }

    function applyNodeLanguage(lang) {
      const pack = getLoadedLangPack(lang) || getLoadedLangPack('en');
      if (pack && pack.ui) {
        CURRENT_UI = Object.assign({}, BOOT_UI_FALLBACK, pack.ui);
      }
      if (pack && pack.areas) {
        for (const [k, am] of Object.entries(AREA_META)) {
          if (pack.areas[k]) am.label = pack.areas[k];
        }
      }
      COND_LOC = (pack && pack.condLoc && typeof pack.condLoc === 'object') ? pack.condLoc : {};
      COND_LOC_LOWER = {};
      for (const [k, v] of Object.entries(COND_LOC)) {
        if (v) COND_LOC_LOWER[k.toLowerCase()] = v;
      }
      const packNodes = (pack && pack.nodes) ? pack.nodes : {};
      (DB.nodes || []).forEach(n => {
        const pn = packNodes[n.id];
        n.name = (pn && pn.name) ? pn.name : n.id;
        n.desc = (pn && pn.desc) ? pn.desc : '';
        n.cat = (pn && pn.cat) ? pn.cat : (n.catId || '');
        n.eff = (pn && Array.isArray(pn.eff)) ? pn.eff : [];
        if (Array.isArray(n.blds)) {
          const pBlds = (pn && pn.blds) ? pn.blds : {};
          n.blds.forEach(b => {
            const pb = pBlds[b.id];
            b.name = (pb && pb.name) ? pb.name : b.id;
            b.desc = (pb && pb.desc) ? pb.desc : '';
            b.stats = (pb && pb.stats) ? pb.stats : '';
            b.effects = (pb && pb.effects) ? pb.effects : '';
            b.upkeep = (pb && Array.isArray(pb.upkeep)) ? pb.upkeep : [];
            b.produces = (pb && Array.isArray(pb.produces)) ? pb.produces : [];
          });
        }
        if (Array.isArray(n.unlocks)) {
          const pUnlocks = (pn && pn.unlocks) ? pn.unlocks : {};
          n.unlocks.forEach(u => {
            const pu = pUnlocks[u.id];
            u.name = (pu && pu.name) ? pu.name : u.id;
            u.type = (pu && pu.type) ? pu.type : (u.kind || '');
            u.desc = (pu && pu.desc) ? pu.desc : '';
            u.stats = (pu && pu.stats) ? pu.stats : '';
            u.effects = (pu && pu.effects) ? pu.effects : '';
          });
        }
      });
      if (getLoadedLangDetailPack(lang)) {
        applyNodeDetailLanguage(lang);
      }
      if (Array.isArray(state.navStack)) {
        state.navStack.forEach(entry => {
          const nd = NODE_MAP.get(entry.nodeId);
          if (nd && nd.name) entry.nodeName = nd.name;
        });
      }
    }

    function applyStaticI18n() {
      if (typeof document === 'undefined') return;
      const metaEntry = LANG_BY_CODE.get(state.lang);
      document.documentElement.lang = (metaEntry && metaEntry.htmlLang) ? metaEntry.htmlLang : 'en';
      document.title = t('pageTitle');
      const setTxt = (id, val) => { const el = $(id); if (el) el.textContent = val; };
      setTxt('bootTitle', t('bootTitle'));
      setTxt('bootSub', t('bootSub'));
      setTxt('navPortalLink', t('navPortal'));
      setTxt('navTechLink', t('navTech'));
      setTxt('navSubtitle', t('navSubtitle'));
      setTxt('brandTitle', t('brandTitle'));
      setTxt('tabEng', t('tabEng'));
      setTxt('tabPhy', t('tabPhy'));
      setTxt('tabSoc', t('tabSoc'));
      setTxt('tabAsc', t('tabAsc'));
      setTxt('btnClearSel', t('clearSel'));
      setTxt('btnCenterSel', t('centerSel'));
      setTxt('btnFitScreen', t('fitScreen'));
      setTxt('btnCloseJson', t('closeBtn'));
      setTxt('footerDisclaimer', t('footerDisclaimer'));
      const searchEl = $('searchInput');
      if (searchEl) {
        const total = (DB && DB.nodes) ? DB.nodes.length : 0;
        searchEl.placeholder = t('searchPlaceholder', { n: total });
      }
      const portalEl = $('navPortalLink');
      if (portalEl) portalEl.href = `../index.html?lang=${encodeURIComponent(state.lang)}`;
      const techEl = $('navTechLink');
      if (techEl) techEl.href = `./index.html?lang=${encodeURIComponent(state.lang)}`;
      const leg = $('floatingLegend');
      if (leg) {
        leg.querySelectorAll('[data-i18n]').forEach(el => {
          el.textContent = t(el.dataset.i18n);
        });
      }
      populateLangSelect();
    }

    async function applyLanguage(lang, opts = {}) {
      const nextLang = normalizeLang(lang) || (LANG_BY_CODE.has('en') ? 'en' : LANG_MANIFEST[0].code);
      try {
        await loadLangPack(nextLang);
      } catch (err) {
        console.warn('[Stellaris TechTree] language load failed, falling back to en:', err);
        if (nextLang !== 'en' && LANG_BY_CODE.has('en')) {
          await loadLangPack('en').catch(() => {});
        }
      }
      state.lang = nextLang;
      applyNodeLanguage(nextLang);
      invalidateAreaLayers();
      applyStaticI18n();
      if (opts.persist) {
        try { localStorage.setItem(LANG_STORAGE_KEY, nextLang); } catch {}
      }
      if (opts.syncUrl && typeof history !== 'undefined' && history.replaceState) {
        try {
          const url = new URL(window.location.href);
          url.searchParams.set('lang', nextLang);
          history.replaceState(null, '', url.pathname + url.search + url.hash);
        } catch {}
      }
      if (opts.rerender) {
        renderAll('none');
        ensureLangDetailsLoaded(nextLang);
        scheduleIdlePrerender(300);
      }
    }

    function rebuildIndexes() {
      NODE_MAP.clear();
      IN_EDGES.clear();
      OUT_EDGES.clear();
      invalidateAreaLayers();
      (DB.nodes || []).forEach(n => {
        NODE_MAP.set(n.id, n);
        IN_EDGES.set(n.id, []);
        OUT_EDGES.set(n.id, []);
      });
      (DB.edges || []).forEach(e => {
        if (IN_EDGES.has(e.target)) IN_EDGES.get(e.target).push(e);
        if (OUT_EDGES.has(e.source)) OUT_EDGES.get(e.source).push(e);
      });
      applyNodeLanguage(state.lang);
    }

    function escapeHtml(s) {
      return String(s == null ? '' : s)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;');
    }

    const DLC_NAMES = {
      has_shroud_dlc: '虚境之影',
      has_utopia: '乌托邦',
      has_apocalypse: '启示录',
      has_megacorp: '寰宇企业',
      has_federations: '联邦',
      has_nemesis: '复仇女神',
      has_overlord: '霸主',
      has_paragons: '银河楷模',
      has_astral_planes: '星界裂隙',
      has_machine_age: '机械时代',
      has_cosmic_storms: '宇宙风暴',
      has_grand_archive: '星海档案馆',
      has_biogenesis: '生物起源',
      has_first_contact_dlc: '初次接触',
      has_ancient_relics_dlc: '远古遗物',
      has_ancrel: '远古遗物',
      has_distant_stars_dlc: '遥远繁星',
      has_leviathans: '利维坦',
      has_synthetic_dawn: '智械黎明',
      has_toxoids: '毒圣',
      has_aquatics: '水生种族',
      has_necroids: '死灵种族',
      has_lithoids: '石质种族',
      has_humanoids: '类人种族',
      has_plantoids: '植物种族',
    };

    const BOOL_TRIGGERS = {
      is_nomadic: ['仅限非定居（游牧方舟）帝国', '仅限定居帝国'],
      country_uses_bio_ships: ['使用生物舰船体系', '使用常规机械舰船体系'],
      is_materialist: ['唯物主义思潮', '非唯物主义思潮'],
      is_spiritualist: ['唯心主义思潮', '非唯心主义思潮'],
      is_militarist: ['军国主义思潮', '非军国主义思潮'],
      is_pacifist: ['和平主义思潮', '非和平主义思潮'],
      is_xenophile: ['亲外主义思潮', '非亲外主义思潮'],
      is_xenophobe: ['排外主义思潮', '非排外主义思潮'],
      is_egalitarian: ['平等主义思潮', '非平等主义思潮'],
      is_authoritarian: ['威权主义思潮', '非威权主义思潮'],
      is_gestalt: ['格式塔政体（机械/蜂群）', '非格式塔政体'],
      is_machine_empire: ['机械智能政体', '非机械智能政体'],
      is_hive_empire: ['蜂巢思维政体', '非蜂巢思维政体'],
      is_megacorp: ['巨型企业政体', '非巨型企业政体'],
      is_regular_empire: ['常规个体政体', '非常规个体政体'],
      is_individual_machine: ['个体机械帝国', '非个体机械帝国'],
      is_homicidal: ['极端灭绝政体', '非极端灭绝政体'],
      is_cyborg_empire: ['义体飞升帝国', '非义体飞升帝国'],
      is_synthetic_empire: ['合成人飞升帝国', '非合成人飞升帝国'],
      is_psionic_empire: ['灵能飞升帝国', '非灵能飞升帝国'],
      is_wilderness_empire: ['荒野生态帝国', '非荒野生态帝国'],
      is_ai: ['为 AI 帝国', '为玩家帝国'],
      has_federation: ['已加入联邦', '未加入联邦'],
      is_overlord: ['为宗主国', '非宗主国'],
      is_subject: ['为附庸国', '非附庸国'],
      is_galactic_emperor: ['为银河帝国皇帝', '非银河帝国皇帝'],
      is_galactic_custodian: ['为银河监管人', '非银河监管人'],
      has_crisis_level: ['已开启天灾阶段', '未开启天灾阶段'],
      is_crisis_faction: ['为天灾派系', '非天灾派系'],
      is_fallen_empire: ['为失落帝国', '非失落帝国'],
      has_total_war_cb: ['拥有全面战争宣战借口', '无全面战争宣战借口'],
      is_at_war: ['正处于战争状态', '处于和平状态'],
      is_specialist_subject: ['为专业附庸', '非专业附庸'],
      has_any_megastructure_in_empire: ['帝国境内已存在巨构建筑', '帝国境内尚无巨构建筑'],
      has_any_hyper_relay: ['已建造超空间中继器', '尚未建造超空间中继器'],
      has_any_gateway: ['境内已存在星门', '境内尚无星门'],
      is_waystation_starbase: ['为游牧中继星基', '非游牧中继星基'],
      has_encountered_other_species: ['已接触其他智慧物种', '尚未接触其他智慧物种'],
      has_communications: ['已与其他帝国建交', '尚未与其他帝国建交'],
      has_market_access: ['已接入星海市场', '尚未接入星海市场'],
      is_galactic_community_member: ['为星海共同体成员', '非星海共同体成员'],
      is_galactic_council_member: ['为星海理事会成员', '非星海理事会成员'],
      is_federation_leader: ['为联邦盟主', '非联邦盟主'],
      has_orbital_ring: ['已建有轨道环', '尚未建有轨道环'],
      always: ['恒成立', '恒不成立'],
    };

    const NUM_TRIGGERS = {
      num_ascension_perks: '已解锁飞升槽数量',
      num_owned_planets: '己方殖民星球数',
      count_owned_planet: '己方殖民星球数',
      num_starbases: '拥有星基数量',
      years_passed: '游戏已过年数',
      mid_game_years_passed: '中期已过年数',
      end_game_years_passed: '后期已过年数',
      num_pops: '帝国总人口数',
      num_researched_techs: '已研发科技数量',
      count_tech_options: '可选科技数量',
      num_traditions: '已采纳传统数量',
      num_communications: '已建交帝国数量',
      empire_size: '帝国规模',
      count_owned_pop: '己方人口数',
      count_owned_pop_group: '己方人口组数',
    };

    const SCOPE_LABELS = {
      any_owned_planet: '任意己方星球满足',
      any_planet_within_border: '境内任意星球满足',
      any_system_within_border: '境内任意星系满足',
      any_owned_pop: '任意己方人口满足',
      any_owned_pop_group: '任意己方人口组满足',
      any_owned_species: '任意己方物种满足',
      any_owned_leader: '任意己方领袖满足',
      any_pool_leader: '领袖池任意领袖满足',
      any_owned_starbase: '任意己方星基满足',
      any_owned_megastructure: '任意己方巨构满足',
      any_owned_ship: '任意己方舰船满足',
      any_owned_fleet: '任意己方舰队满足',
      any_neighbor_country: '任意邻国满足',
      any_relation: '任意外交国家满足',
      any_country: '任意已知国家满足',
      owner: '所属帝国满足',
      capital_scope: '首都星球满足',
      federation: '所属联邦满足',
      any_owned_nonprimary_starbase: '任意己方非主星基满足',
      solar_system: '所在星系满足',
      species: '物种',
      space_owner: '星系归属帝国满足',
      any_system_megastructure: '星系内存在巨构满足',
    };

    const VALUE_PREFIX_LABELS = {
      has_modifier: '拥有修正',
      has_country_modifier: '拥有帝国修正',
      has_planet_modifier: '星球拥有修正',
      has_civic: '国民理念含',
      has_valid_civic: '生效国民理念含',
      has_ethic: '思潮含',
      has_origin: '起源为',
      has_authority: '政体权限为',
      has_tradition: '已采纳传统',
      has_active_tradition: '已采纳传统',
      has_swapped_tradition: '已采纳传统',
      has_tradition_category: '已开启传统树',
      has_ascension_perk: '已选飞升',
      has_technology: '已研发科技',
      has_tech_option: '科技池刷出',
      has_policy_flag: '已启用政策',
      has_strategic_resource: '已开采战略资源',
      has_resource: '拥有资源',
      has_building: '拥有建筑',
      has_building_construction: '正在建造建筑',
      has_district: '拥有区划',
      has_edict: '已启用法令',
      has_trait: '物种含特质',
      has_species_trait: '物种含特质',
      has_leader_trait: '领袖含特质',
      has_megastructure: '拥有巨构',
      has_upgraded_megastructure: '拥有已升级巨构',
      has_deposit: '拥有地块/障碍',
      has_country_flag: '已触发状态标记',
      has_global_flag: '全局已触发标记',
      has_planet_flag: '星球含标记',
      is_planet_class: '星球类型为',
      is_country_type: '国家类型为',
      is_species_class: '物种类别为',
      is_archetype: '物种原型为',
      has_federation_type: '联邦类型为',
      has_seen_any_bypass: '已发现星系通道类型',
      has_starbase_building: '星基建有建筑',
      has_starbase_module: '星基装有模块',
      has_relic: '拥有遗珍',
      has_specimen: '拥有藏品',
      has_government: '政府类型为',
      has_component: '舰船装有组件',
      has_ship_size: '拥有舰船类型',
      is_ship_size: '舰船类型为',
      is_star_class: '恒星类型为',
      has_star_flag: '星系含标记',
      has_situation_flag: '局势含标记',
      has_federation_perk: '联邦特质含',
      has_agenda: '议程为',
      has_council_position: '内阁职位含',
    };

    const DLC_NAMES_EN = {
      has_shroud_dlc: 'Shadows of the Shroud', has_utopia: 'Utopia', has_apocalypse: 'Apocalypse',
      has_megacorp: 'MegaCorp', has_federations: 'Federations', has_nemesis: 'Nemesis',
      has_overlord: 'Overlord', has_paragons: 'Galactic Paragons', has_astral_planes: 'Astral Planes',
      has_machine_age: 'The Machine Age', has_cosmic_storms: 'Cosmic Storms', has_grand_archive: 'Grand Archive',
      has_biogenesis: 'BioGenesis', has_first_contact_dlc: 'First Contact', has_ancient_relics_dlc: 'Ancient Relics',
      has_ancrel: 'Ancient Relics', has_distant_stars_dlc: 'Distant Stars', has_leviathans: 'Leviathans',
      has_synthetic_dawn: 'Synthetic Dawn', has_toxoids: 'Toxoids', has_aquatics: 'Aquatics',
      has_necroids: 'Necroids', has_lithoids: 'Lithoids', has_humanoids: 'Humanoids', has_plantoids: 'Plantoids',
    };

    const BOOL_TRIGGERS_EN = {
      is_nomadic: ['Nomadic (Arkship) Empire Only', 'Settled Empire Only'],
      country_uses_bio_ships: ['Uses Biological Ships', 'Uses Mechanical Ships'],
      is_materialist: ['Materialist Ethic', 'Not Materialist'],
      is_spiritualist: ['Spiritualist Ethic', 'Not Spiritualist'],
      is_militarist: ['Militarist Ethic', 'Not Militarist'],
      is_pacifist: ['Pacifist Ethic', 'Not Pacifist'],
      is_xenophile: ['Xenophile Ethic', 'Not Xenophile'],
      is_xenophobe: ['Xenophobe Ethic', 'Not Xenophobe'],
      is_egalitarian: ['Egalitarian Ethic', 'Not Egalitarian'],
      is_authoritarian: ['Authoritarian Ethic', 'Not Authoritarian'],
      is_gestalt: ['Gestalt Consciousness (Machine / Hive)', 'Non-Gestalt Empire'],
      is_machine_empire: ['Machine Intelligence', 'Not Machine Intelligence'],
      is_hive_empire: ['Hive Mind', 'Not Hive Mind'],
      is_megacorp: ['MegaCorp Authority', 'Not MegaCorp'],
      is_regular_empire: ['Regular Individualist Empire', 'Not Regular Empire'],
      is_individual_machine: ['Individualist Machine Empire', 'Not Individualist Machine'],
      is_homicidal: ['Genocidal Empire', 'Not Genocidal'],
      is_cyborg_empire: ['Cybernetic Ascension Empire', 'Not Cybernetic Empire'],
      is_synthetic_empire: ['Synthetic Ascension Empire', 'Not Synthetic Empire'],
      is_psionic_empire: ['Psionic Ascension Empire', 'Not Psionic Empire'],
      is_wilderness_empire: ['Wilderness Empire', 'Not Wilderness Empire'],
      is_ai: ['AI Empire', 'Player Empire'],
      has_federation: ['In a Federation', 'Not in a Federation'],
      is_overlord: ['Is Overlord', 'Not Overlord'],
      is_subject: ['Is Subject', 'Not Subject'],
      is_galactic_emperor: ['Is Galactic Emperor', 'Not Galactic Emperor'],
      is_galactic_custodian: ['Is Galactic Custodian', 'Not Galactic Custodian'],
      has_crisis_level: ['Has Crisis Level', 'No Crisis Level'],
      is_crisis_faction: ['Is Crisis Faction', 'Not Crisis Faction'],
      is_fallen_empire: ['Is Fallen Empire', 'Not Fallen Empire'],
      has_total_war_cb: ['Has Total War CB', 'No Total War CB'],
      is_at_war: ['At War', 'At Peace'],
      is_specialist_subject: ['Is Specialist Subject', 'Not Specialist Subject'],
      has_any_megastructure_in_empire: ['Has Megastructure in Empire', 'No Megastructure in Empire'],
      has_any_hyper_relay: ['Has Hyper Relay', 'No Hyper Relay'],
      has_any_gateway: ['Has Gateway in Empire', 'No Gateway in Empire'],
      is_waystation_starbase: ['Is Waystation Starbase', 'Not Waystation Starbase'],
      has_encountered_other_species: ['Encountered Other Species', 'Has Not Encountered Other Species'],
      has_communications: ['Has Communications', 'No Communications'],
      has_market_access: ['Has Galactic Market Access', 'No Market Access'],
      is_galactic_community_member: ['Galactic Community Member', 'Not Galactic Community Member'],
      is_galactic_council_member: ['Galactic Council Member', 'Not Galactic Council Member'],
      is_federation_leader: ['Federation President', 'Not Federation President'],
      has_orbital_ring: ['Has Orbital Ring', 'No Orbital Ring'],
      always: ['Always True', 'Always False'],
    };

    const NUM_TRIGGERS_EN = {
      num_ascension_perks: 'Ascension Perks Unlocked',
      num_owned_planets: 'Owned Colonies',
      count_owned_planet: 'Owned Colonies',
      num_starbases: 'Owned Starbases',
      years_passed: 'Years Passed',
      mid_game_years_passed: 'Mid-Game Years Passed',
      end_game_years_passed: 'End-Game Years Passed',
      num_pops: 'Total Empire Pops',
      num_researched_techs: 'Researched Technologies',
      count_tech_options: 'Tech Alternatives',
      num_traditions: 'Adopted Traditions',
      num_communications: 'Empire Contacts',
      empire_size: 'Empire Size',
      count_owned_pop: 'Owned Pops',
      count_owned_pop_group: 'Owned Pop Groups',
    };

    const SCOPE_LABELS_EN = {
      any_owned_planet: 'Any Owned Planet',
      any_planet_within_border: 'Any Planet Within Borders',
      any_system_within_border: 'Any System Within Borders',
      any_owned_pop: 'Any Owned Pop',
      any_owned_pop_group: 'Any Owned Pop Group',
      any_owned_species: 'Any Owned Species',
      any_owned_leader: 'Any Owned Leader',
      any_pool_leader: 'Any Pool Leader',
      any_owned_starbase: 'Any Owned Starbase',
      any_owned_megastructure: 'Any Owned Megastructure',
      any_owned_ship: 'Any Owned Ship',
      any_owned_fleet: 'Any Owned Fleet',
      any_neighbor_country: 'Any Neighbor Country',
      any_relation: 'Any Diplomatic Relation',
      any_country: 'Any Known Country',
      owner: 'Owner Empire',
      capital_scope: 'Capital Planet',
      federation: 'Federation',
      any_owned_nonprimary_starbase: 'Any Non-Primary Starbase',
      solar_system: 'Solar System',
      space_owner: 'System Owner',
      any_system_megastructure: 'Any Megastructure in System',
    };

    const VALUE_PREFIX_LABELS_EN = {
      has_modifier: 'Has Modifier',
      has_country_modifier: 'Has Empire Modifier',
      has_planet_modifier: 'Planet Has Modifier',
      has_civic: 'Has Civic',
      has_valid_civic: 'Has Active Civic',
      has_ethic: 'Has Ethic',
      has_origin: 'Origin',
      has_authority: 'Authority',
      has_tradition: 'Has Tradition',
      has_active_tradition: 'Has Tradition',
      has_swapped_tradition: 'Has Tradition',
      has_tradition_category: 'Has Tradition Tree',
      has_ascension_perk: 'Has Ascension Perk',
      has_technology: 'Has Technology',
      has_tech_option: 'Has Tech Option',
      has_policy_flag: 'Has Policy',
      has_strategic_resource: 'Harvests Strategic Resource',
      has_resource: 'Has Resource',
      has_building: 'Has Building',
      has_building_construction: 'Constructing Building',
      has_district: 'Has District',
      has_edict: 'Active Edict',
      has_trait: 'Species Has Trait',
      has_species_trait: 'Species Has Trait',
      has_leader_trait: 'Leader Has Trait',
      has_megastructure: 'Has Megastructure',
      has_upgraded_megastructure: 'Has Upgraded Megastructure',
      has_deposit: 'Has Deposit / Blocker',
      has_country_flag: 'Has Empire Flag',
      has_global_flag: 'Has Global Flag',
      has_planet_flag: 'Planet Has Flag',
      is_planet_class: 'Planet Class',
      is_country_type: 'Country Type',
      is_species_class: 'Species Class',
      has_federation_type: 'Federation Type',
      has_seen_any_bypass: 'Discovered Bypass Type',
      has_starbase_building: 'Starbase Has Building',
      has_starbase_module: 'Starbase Has Module',
      has_relic: 'Has Relic',
      has_specimen: 'Has Specimen',
      has_government: 'Government',
      has_component: 'Ship Has Component',
      has_ship_size: 'Has Ship Class',
      is_ship_size: 'Ship Class',
      is_star_class: 'Star Class',
      has_star_flag: 'System Has Flag',
      has_situation_flag: 'Situation Has Flag',
      has_federation_perk: 'Has Federation Perk',
      has_agenda: 'Active Agenda',
      has_council_position: 'Has Council Position',
    };

    const OP_PRETTY = { '>=': '≥', '<=': '≤', '!=': '≠', '>': '>', '<': '<', '=': '=' };

    function prettyFallbackId(raw) {
      let s = String(raw || '').trim().replace(/^"|"$/g, '');
      s = s.replace(/^(?:leader_trait_|trait_|civic_|ethic_|origin_|auth_|tr_|tech_|ap_|building_|district_|edict_|policy_flag_|sr_|d_|starbase_|mod_)/i, '');
      return s.replace(/_/g, ' ').trim() || String(raw || '');
    }

    function lookupCondLoc(raw, fallbackStrip = true) {
      const key = String(raw || '').trim().replace(/^"|"$/g, '');
      if (!key) return '';
      const node = NODE_MAP.get(key);
      if (node && node.name) return node.name;
      if (COND_LOC[key]) return COND_LOC[key];
      const low = key.toLowerCase();
      if (COND_LOC_LOWER[low]) return COND_LOC_LOWER[low];
      // Level suffix fallback e.g. leader_trait_expertise_statecraft_2
      const lm = key.match(/^(.+)_([1-5])$/);
      if (lm) {
        const base = COND_LOC[lm[1]] || COND_LOC_LOWER[lm[1].toLowerCase()];
        if (base) {
          const romans = { '1': ' I', '2': ' II', '3': ' III', '4': ' IV', '5': ' V' };
          return base + (romans[lm[2]] || '');
        }
      }
      return fallbackStrip ? prettyFallbackId(key) : key;
    }

    function parseKvString(str) {
      const m = String(str || '').trim().match(/^([A-Za-z0-9_.\-:\?]+)\s*(=|!=|>=|<=|>|<)\s*(.+)$/);
      if (!m) return null;
      return { k: m[1].trim(), op: m[2], v: m[3].trim().replace(/^"|"$/g, '') };
    }

    function resolveDlcDisplayName(keyOrVal) {
      const raw = String(keyOrVal || '').trim().replace(/^"|"$/g, '');
      const low = raw.toLowerCase();
      const isEn = state.lang !== 'zh';
      const dlcMap = isEn ? DLC_NAMES_EN : DLC_NAMES;
      // 1. Prefer vanilla bilingual localization resolved at build time into COND_LOC
      const condHit = COND_LOC[raw] || COND_LOC_LOWER[low];
      if (condHit) return condHit;
      // 2. Try normalized trigger key (e.g. "Force of Will" -> has_force_of_will_dlc)
      const normSlug = low.replace(/[^a-z0-9]+/g, '_').replace(/^_+|_+$/g, '');
      const candKeys = [low, `has_${normSlug}_dlc`, `has_${normSlug}`];
      for (const ck of candKeys) {
        if (COND_LOC_LOWER[ck]) return COND_LOC_LOWER[ck];
        if (dlcMap[ck]) return dlcMap[ck];
      }
      if (low.startsWith('has_')) {
        const stripped = low.replace(/^has_/, '').replace(/_dlc$/, '').replace(/_/g, ' ').trim();
        return stripped ? stripped.replace(/\b\w/g, c => c.toUpperCase()) : raw;
      }
      return raw;
    }

    function formatDlcKey(k, isYes) {
      const isEn = state.lang !== 'zh';
      const name = resolveDlcDisplayName(k);
      if (isEn) return isYes ? `Has "${name}" DLC` : `Does NOT have "${name}" DLC`;
      return isYes ? `拥有《${name}》DLC` : `未拥有《${name}》DLC`;
    }

    function extractBlockKvMap(v) {
      const map = {};
      const items = Array.isArray(v) ? v : [v];
      for (const it of items) {
        if (typeof it === 'string') {
          const kv = parseKvString(it);
          if (kv) map[kv.k.toLowerCase()] = kv;
        }
      }
      return map;
    }

    function humanizeLeaf(s) {
      const raw = String(s || '').trim();
      if (!raw) return '';
      const isEn = state.lang !== 'zh';
      const boolMap = isEn ? BOOL_TRIGGERS_EN : BOOL_TRIGGERS;
      const numMap = isEn ? NUM_TRIGGERS_EN : NUM_TRIGGERS;
      const valMap = isEn ? VALUE_PREFIX_LABELS_EN : VALUE_PREFIX_LABELS;
      const dlcMap = isEn ? DLC_NAMES_EN : DLC_NAMES;
      const q = txt => isEn ? `"${txt}"` : `「${txt}」`;
      const kv = parseKvString(raw);
      if (!kv) {
        const locHit = lookupCondLoc(raw, false);
        return locHit !== raw ? q(locHit) : prettyFallbackId(raw);
      }
      const { k, op, v } = kv;
      const kl = k.toLowerCase();
      const vl = v.toLowerCase();

      if (kl === 'host_has_dlc') {
        const dlcName = resolveDlcDisplayName(v);
        return isEn ? `Has "${dlcName}" DLC` : `拥有《${dlcName}》DLC`;
      }
      if (dlcMap[kl] || /^has_[a-z0-9_]+_dlc$/.test(kl) || kl === 'has_infernals' || kl === 'has_distar' || kl === 'has_ancrel') {
        if (vl === 'yes' || vl === 'no') return formatDlcKey(kl, vl === 'yes');
      }
      if (boolMap[kl] && (vl === 'yes' || vl === 'no')) {
        return vl === 'yes' ? boolMap[kl][0] : boolMap[kl][1];
      }
      if (numMap[kl]) {
        const opStr = OP_PRETTY[op] || op;
        return `${numMap[kl]} ${opStr} ${v}`;
      }
      if (kl === 'trait' || kl === 'has_researcher_trait') {
        const tName = lookupCondLoc(v);
        return isEn ? `Council Scientist has trait "${tName}"` : `内阁科学家含特质「${tName}」`;
      }
      if (valMap[kl]) {
        const label = valMap[kl];
        if (vl === 'yes' || vl === 'no') {
          if (isEn) return vl === 'yes' ? label : `Not: ${label}`;
          return vl === 'yes' ? label : `未${label}`;
        }
        const locVal = lookupCondLoc(v);
        if (isEn) return op === '!=' ? `Not ${label}: ${locVal}` : `${label}: ${locVal}`;
        if (op === '!=') return `非${label}「${locVal}」`;
        return `${label}「${locVal}」`;
      }
      if (kl === 'size' || kl === 'starbase_size') {
        const sv = lookupCondLoc(v);
        return isEn ? `Starbase Tier: ${sv}` : `星基等级为「${sv}」`;
      }
      if (kl === 'count' || kl === 'amount' || kl === 'value') {
        return `${isEn ? 'Count' : '数量'} ${OP_PRETTY[op] || op} ${v}`;
      }
      if (vl === 'yes' || vl === 'no') {
        const kLoc = lookupCondLoc(k);
        if (isEn) return vl === 'yes' ? `Meets "${kLoc}"` : `Does NOT meet "${kLoc}"`;
        return vl === 'yes' ? `满足「${kLoc}」` : `不满足「${kLoc}」`;
      }
      if (/^[+-]?\d+(\.\d+)?$/.test(v)) {
        const kLoc = lookupCondLoc(k);
        return `${kLoc} ${OP_PRETTY[op] || op} ${v}`;
      }
      const kLoc = lookupCondLoc(k);
      const vLoc = lookupCondLoc(v);
      return isEn ? `${kLoc}: ${vLoc}` : `${kLoc}为「${vLoc}」`;
    }

    function normalizeCondNode(expr) {
      if (expr == null) return null;
      const isEn = state.lang !== 'zh';
      const andLabel = isEn ? 'All of' : '同时满足';
      if (typeof expr === 'string') {
        const txt = humanizeLeaf(expr);
        return txt ? { kind: 'leaf', text: txt } : null;
      }
      if (Array.isArray(expr)) {
        const children = expr.map(normalizeCondNode).filter(Boolean);
        if (!children.length) return null;
        if (children.length === 1) return children[0];
        return { kind: 'group', op: 'AND', label: andLabel, badgeCls: 'op-and', children };
      }
      if (typeof expr === 'object') {
        const entries = Object.entries(expr);
        if (!entries.length) return null;
        const nodes = entries.map(([k, v]) => normalizeBlockEntry(k, v)).filter(Boolean);
        if (!nodes.length) return null;
        if (nodes.length === 1) return nodes[0];
        return { kind: 'group', op: 'AND', label: andLabel, badgeCls: 'op-and', children: nodes };
      }
      return { kind: 'leaf', text: String(expr) };
    }

    function normalizeBlockEntry(k, v) {
      const ku = k.toUpperCase();
      const kl = k.toLowerCase();
      const isEn = state.lang !== 'zh';
      const scopeMap = isEn ? SCOPE_LABELS_EN : SCOPE_LABELS;
      const valMap = isEn ? VALUE_PREFIX_LABELS_EN : VALUE_PREFIX_LABELS;
      const numMap = isEn ? NUM_TRIGGERS_EN : NUM_TRIGGERS;

      if (ku === 'NOR') {
        const arr = (Array.isArray(v) ? v : [v]).map(normalizeCondNode).filter(Boolean);
        if (!arr.length) return null;
        return { kind: 'group', op: 'NOR', label: isEn ? 'None of' : '以下均不满足', badgeCls: 'op-nor', children: arr };
      }
      if (ku === 'NAND') {
        const arr = (Array.isArray(v) ? v : [v]).map(normalizeCondNode).filter(Boolean);
        if (!arr.length) return null;
        return { kind: 'group', op: 'NAND', label: isEn ? 'Not all of' : '不能同时满足', badgeCls: 'op-nand', children: arr };
      }
      if (ku === 'NOT') {
        const arr = (Array.isArray(v) ? v : [v]).map(normalizeCondNode).filter(Boolean);
        if (!arr.length) return null;
        if (arr.length === 1) {
          return { kind: 'group', op: 'NOT', label: isEn ? 'Not' : '不满足', badgeCls: 'op-not', children: arr };
        }
        return { kind: 'group', op: 'NOR', label: isEn ? 'None of' : '以下均不满足', badgeCls: 'op-nor', children: arr };
      }
      if (ku === 'OR') {
        const rawArr = (Array.isArray(v) ? v : [v]).map(normalizeCondNode).filter(Boolean);
        const seenTxt = new Set();
        const arr = rawArr.filter(c => {
          if (c.kind !== 'leaf') return true;
          if (seenTxt.has(c.text)) return false;
          seenTxt.add(c.text);
          return true;
        });
        if (!arr.length) return null;
        if (arr.length === 1) return arr[0];
        return { kind: 'group', op: 'OR', label: isEn ? 'Any of' : '满足以下任一', badgeCls: 'op-or', children: arr };
      }
      if (ku === 'AND' || kl === 'limit' || kl === 'custom_tooltip') {
        const arr = (Array.isArray(v) ? v : [v]).map(normalizeCondNode).filter(Boolean);
        if (!arr.length) return null;
        if (arr.length === 1) return arr[0];
        return { kind: 'group', op: 'AND', label: isEn ? 'All of' : '同时满足', badgeCls: 'op-and', children: arr };
      }

      if (kl === 'has_trait_in_council' || kl === 'has_scientist_trait_in_council' || kl === 'has_councilor') {
        const kvMap = extractBlockKvMap(v);
        if (kvMap.trait) {
          const tName = lookupCondLoc(kvMap.trait.v);
          return { kind: 'leaf', text: isEn ? `Council Scientist has trait "${tName}"` : `内阁科学家含特质「${tName}」` };
        }
        if (typeof v === 'string') {
          const tName = lookupCondLoc(v);
          return { kind: 'leaf', text: isEn ? `Council Scientist has trait "${tName}"` : `内阁科学家含特质「${tName}」` };
        }
      }
      if (kl === 'count_starbase_sizes') {
        const kvMap = extractBlockKvMap(v);
        const parts = [];
        if (kvMap.starbase_size) {
          const sbName = lookupCondLoc(kvMap.starbase_size.v);
          parts.push(isEn ? `"${sbName}"` : `「${sbName}」`);
        }
        if (kvMap.count) {
          parts.push(`${isEn ? 'count' : '数量'} ${OP_PRETTY[kvMap.count.op] || kvMap.count.op} ${kvMap.count.v}`);
        }
        if (parts.length) return { kind: 'leaf', text: isEn ? `Has Starbase ${parts.join(' ')}` : `拥有星基${parts.join(' ')}` };
      }
      if (kl === 'has_resource' || kl === 'has_monthly_income') {
        const kvMap = extractBlockKvMap(v);
        if (kvMap.type) {
          const rName = lookupCondLoc(kvMap.type.v);
          const amt = kvMap.amount || kvMap.value;
          if (isEn) {
            const prefix = kl === 'has_monthly_income' ? 'Monthly Income' : 'Has Resource';
            const tail = amt ? ` (${OP_PRETTY[amt.op] || amt.op} ${amt.v})` : '';
            return { kind: 'leaf', text: `${prefix}: ${rName}${tail}` };
          }
          const prefix = kl === 'has_monthly_income' ? '月产出资源' : '拥有资源';
          const tail = amt ? `（${OP_PRETTY[amt.op] || amt.op} ${amt.v}）` : '';
          return { kind: 'leaf', text: `${prefix}「${rName}」${tail}` };
        }
      }
      if (kl === 'num_owned_planets' || kl === 'count_owned_planet') {
        const kvMap = extractBlockKvMap(v);
        if (kvMap.count) {
          const lbl = isEn ? 'Owned Colonies' : '己方殖民星球数';
          return { kind: 'leaf', text: `${lbl} ${OP_PRETTY[kvMap.count.op] || kvMap.count.op} ${kvMap.count.v}` };
        }
      }

      if (scopeMap[kl]) {
        const arr = (Array.isArray(v) ? v : [v]).map(normalizeCondNode).filter(Boolean);
        if (!arr.length) return { kind: 'leaf', text: scopeMap[kl] };
        return { kind: 'group', op: 'SCOPE', label: scopeMap[kl], badgeCls: 'op-scope', children: arr };
      }

      const arr = (Array.isArray(v) ? v : [v]).map(normalizeCondNode).filter(Boolean);
      const label = valMap[kl] || numMap[kl] || lookupCondLoc(k);
      if (!arr.length) return { kind: 'leaf', text: label };
      if (arr.length === 1 && arr[0].kind === 'leaf') {
        return { kind: 'leaf', text: isEn ? `${label}: ${arr[0].text}` : `${label}：${arr[0].text}` };
      }
      return { kind: 'group', op: 'SCOPE', label, badgeCls: 'op-scope', children: arr };
    }

    function condNodeToText(node, depth = 0) {
      if (!node) return '';
      if (node.kind === 'leaf') return node.text;
      const kids = (node.children || []).map(c => condNodeToText(c, depth + 1)).filter(Boolean);
      if (!kids.length) return '';
      const isEn = state.lang !== 'zh';
      if (node.op === 'NOT' && kids.length === 1) return isEn ? `Not: ${kids[0]}` : `不满足：${kids[0]}`;
      if (node.op === 'NOR') return isEn ? `None of (${kids.join(', ')})` : `以下均不满足（${kids.join('、')}）`;
      if (node.op === 'NAND') return isEn ? `Not all of (${kids.join(', ')})` : `不能同时满足（${kids.join('、')}）`;
      if (node.op === 'OR') return isEn ? `Any of (${kids.join(' OR ')})` : `满足以下任一（${kids.join(' 或 ')}）`;
      if (node.op === 'AND') {
        if (isEn) return depth === 0 ? kids.join('; ') : `All of (${kids.join(', ')})`;
        return depth === 0 ? kids.join('；') : `同时满足（${kids.join('、')}）`;
      }
      return isEn ? `${node.label} (${kids.join('; ')})` : `${node.label}（${kids.join('；')}）`;
    }

    function condNodeToHtml(node, depth = 0) {
      if (!node) return '';
      if (node.kind === 'leaf') return `<span class="cond-inline">${escapeHtml(node.text)}</span>`;
      const kids = node.children || [];
      if (!kids.length) return '';
      if (node.op === 'NOT' && kids.length === 1 && kids[0].kind === 'leaf') {
        return `<div class="cond-head"><span class="cond-badge op-not">${state.lang !== 'zh' ? 'Not' : '不满足'}</span><span class="cond-inline">${escapeHtml(kids[0].text)}</span></div>`;
      }
      if (node.op === 'SCOPE' && kids.length === 1 && kids[0].kind === 'leaf') {
        return `<div class="cond-head"><span class="cond-badge op-scope">${escapeHtml(node.label)}</span><span class="cond-inline">${escapeHtml(kids[0].text)}</span></div>`;
      }
      const listHtml = kids.map(c => `<li>${condNodeToHtml(c, depth + 1)}</li>`).join('');
      return `<div class="cond-group"><div class="cond-head"><span class="cond-badge ${node.badgeCls || 'op-and'}">${escapeHtml(node.label)}</span></div><ul class="cond-list">${listHtml}</ul></div>`;
    }

    function formatFriendly(expr, depth = 0) {
      const tree = normalizeCondNode(expr);
      return condNodeToText(tree, depth);
    }

    function renderCondHtml(expr) {
      const tree = normalizeCondNode(expr);
      return condNodeToHtml(tree, 0);
    }

    function formatAstExpr(expr) {
      return formatFriendly(expr, 0);
    }

    function matchesMode(n) {
      if (!n) return false;
      if (state.empireMode === 'settled' && n.nomad === 'nomadic') return false;
      if (state.empireMode === 'nomadic' && n.nomad === 'settled') return false;
      if (state.shipMode === 'mech' && n.ship === 'bio') return false;
      if (state.shipMode === 'bio' && n.ship === 'mech') return false;
      return true;
    }

    function renderModeBadges(n, compact = false) {
      if (!n) return '';
      const out = [];
      if (n.nomad === 'nomadic') {
        out.push(`<span class="node-tag" style="background:rgba(245,158,11,0.20);color:#fcd34d;border:1px solid rgba(245,158,11,0.38);" title="${t('badgeNomadTitle')}">${compact ? t('badgeNomadCompact') : t('badgeNomadFull')}</span>`);
      } else if (n.nomad === 'settled') {
        out.push(`<span class="node-tag" style="background:rgba(56,189,248,0.16);color:#bae6fd;border:1px solid rgba(56,189,248,0.34);" title="${t('badgeSettledTitle')}">${compact ? t('badgeSettledCompact') : t('badgeSettledFull')}</span>`);
      }
      if (n.ship === 'bio') {
        out.push(`<span class="node-tag" style="background:rgba(16,185,129,0.20);color:#6ee7b7;border:1px solid rgba(16,185,129,0.38);" title="${t('badgeBioTitle')}">${compact ? t('badgeBioCompact') : t('badgeBioFull')}</span>`);
      } else if (n.ship === 'mech') {
        out.push(`<span class="node-tag" style="background:rgba(99,102,241,0.22);color:#c7d2fe;border:1px solid rgba(99,102,241,0.38);" title="${t('badgeMechTitle')}">${compact ? t('badgeMechCompact') : t('badgeMechFull')}</span>`);
      }
      return out.join('');
    }

    function computeLineage(rootId) {
      const upSet = new Set(), orSet = new Set(), apSet = new Set(), downSet = new Set();
      const activeEdgeKeys = new Set();
      if (!rootId || !matchesMode(NODE_MAP.get(rootId))) return { upSet, orSet, apSet, downSet, activeEdgeKeys };

      const queue = [rootId];
      const visited = new Set([rootId]);
      while (queue.length) {
        const cur = queue.shift();
        (IN_EDGES.get(cur) || []).forEach(e => {
          if (!matchesMode(NODE_MAP.get(e.source))) return;
          activeEdgeKeys.add(`${e.source}->${e.target}`);
          if (e.relation === 'ap_boost') { apSet.add(e.source); return; }
          if (e.relation === 'prereq_or' && cur === rootId) orSet.add(e.source);
          if (!visited.has(e.source)) {
            visited.add(e.source);
            if (!(e.relation === 'prereq_or' && cur === rootId)) upSet.add(e.source);
            queue.push(e.source);
          }
        });
      }
      (OUT_EDGES.get(rootId) || []).forEach(e => {
        if (!matchesMode(NODE_MAP.get(e.target))) return;
        activeEdgeKeys.add(`${e.source}->${e.target}`);
        downSet.add(e.target);
      });
      return { upSet, orSet, apSet, downSet, activeEdgeKeys };
    }

    function renderBars() {
      const m = DB.meta;
      $('metaSubtitle').textContent = t('metaSub', {
        ver: m.version, tech: m.tech_count, ap: m.ascension_perk_count, bld: m.building_count, edge: m.edge_count,
      });

      document.querySelectorAll('#viewTabs .tab-btn').forEach(btn => {
        const a = btn.dataset.area;
        btn.className = 'tab-btn';
        if (a === state.area && !state.focusOnly) {
          if (a === 'society') btn.classList.add('active-soc');
          else if (a === 'engineering') btn.classList.add('active-eng');
          else if (a === 'ascension') btn.classList.add('active-asc');
          else btn.classList.add('active');
        }
      });

      const fBtn = $('btnToggleFocusOnly');
      fBtn.className = 'btn-ghost' + (state.focusOnly ? ' active-toggle' : '');
      fBtn.textContent = state.focusOnly ? t('focusOnlyOn') : t('focusOnlyOff');

      const areaNodes = DB.nodes.filter(n => n.area === state.area && matchesMode(n));
      const cats = new Map();
      areaNodes.forEach(n => {
        const cid = n.catId || 'other';
        if (!cats.has(cid)) cats.set(cid, { id: cid, name: n.cat || cid, count: 0 });
        cats.get(cid).count++;
      });

      const catList = Array.from(cats.values()).sort((a, b) => b.count - a.count);
      $('catFilterBar').innerHTML = `<span class="bar-label">${getAreaLabel(state.area)}${t('areaZoneSuffix')}</span>` +
        `<button class="chip-btn ${state.catFilter === 'all' ? 'active' : ''}" data-cat="all" type="button">${t('allCount', { n: areaNodes.length })}</button>` +
        catList.map(c => {
          const col = CAT_COLORS[c.id] || '#94a3b8';
          return `<button class="chip-btn ${state.catFilter === c.id ? 'active' : ''}" data-cat="${c.id}" type="button"><span style="display:inline-block;width:7px;height:7px;border-radius:50%;background:${col};margin-right:4px;"></span>${escapeHtml(c.name)} (${c.count})</button>`;
        }).join('');

      const landmarkDefs = [
        { id: 'tech_mega_engineering', icon: '🌐' },
        { id: 'tech_psionic_theory', icon: '🔮' },
        { id: 'tech_synthetic_workers', icon: '🤖' },
        { id: 'ap_mind_over_matter', icon: '👁️' },
        { id: 'ap_galactic_wonders', icon: '⭐' }
      ];
      const landmarks = landmarkDefs
        .filter(x => NODE_MAP.has(x.id) && matchesMode(NODE_MAP.get(x.id)))
        .map(x => ({ id: x.id, label: `${x.icon} ${NODE_MAP.get(x.id).name}` }));

      $('landmarkBar').innerHTML = `
        <span class="bar-label" style="color:#fef08a;">${t('empireMode')}</span>
        <button class="chip-btn ${state.empireMode === 'settled' ? 'active-gold' : ''}" data-emp-mode="settled" type="button">${t('empSettled')}</button>
        <button class="chip-btn ${state.empireMode === 'nomadic' ? 'active-gold' : ''}" data-emp-mode="nomadic" type="button">${t('empNomadic')}</button>
        <button class="chip-btn ${state.empireMode === 'all' ? 'active' : ''}" data-emp-mode="all" type="button">${t('empAll')}</button>
        <span style="color:var(--border-strong);margin:0 2px;">|</span>
        <span class="bar-label">${t('shipLabel')}</span>
        <button class="chip-btn ${state.shipMode === 'all' ? 'active' : ''}" data-ship-mode="all" type="button">${t('shipAll')}</button>
        <button class="chip-btn ${state.shipMode === 'mech' ? 'active' : ''}" data-ship-mode="mech" type="button">${t('shipMech')}</button>
        <button class="chip-btn ${state.shipMode === 'bio' ? 'active' : ''}" data-ship-mode="bio" type="button">${t('shipBio')}</button>
        <span style="color:var(--border-strong);margin:0 2px;">|</span>
        <span class="bar-label">${t('quickJump')}</span>` + landmarks.map(l => `
        <button class="chip-btn ${state.selectedId === l.id ? 'active-gold' : ''}" data-jump="${l.id}" type="button">${escapeHtml(l.label)}</button>
      `).join('');
    }

    function buildOrthoPath(p1, p2, colSpanHint) {
      const R = 8;
      const x1 = p1.rightX, y1 = p1.cy, x2 = p2.leftX, y2 = p2.cy;
      const dy = y2 - y1;
      if (Math.abs(dy) < 1) {
        return `M ${x1} ${y1} L ${x2} ${y2}`;
      }
      const dx = x2 - x1;
      const midX = dx > (colSpanHint + 40)
        ? Math.round(x1 + Math.max(24, colSpanHint * 0.5))
        : Math.round((x1 + x2) / 2);
      const dirY = dy > 0 ? 1 : -1;
      const r = Math.max(0, Math.min(R, Math.abs(dy) / 2, Math.abs(midX - x1) / 2, Math.abs(x2 - midX) / 2));
      if (r < 1) {
        return `M ${x1} ${y1} L ${midX} ${y1} L ${midX} ${y2} L ${x2} ${y2}`;
      }
      return `M ${x1} ${y1} L ${midX - r} ${y1} Q ${midX} ${y1} ${midX} ${y1 + dirY * r} L ${midX} ${y2 - dirY * r} Q ${midX} ${y2} ${midX + r} ${y2} L ${x2} ${y2}`;
    }

    function buildBezierPath(p1, p2, isAscensionGrid) {
      if (!isAscensionGrid) {
        const x1 = p1.rightX, y1 = p1.cy, x2 = p2.leftX, y2 = p2.cy;
        const spanX = Math.abs(x2 - x1);
        const dx = Math.max(54, spanX * 0.46);
        const arcY = (Math.abs(y2 - y1) < 20 && spanX > 140) ? -34 : 0;
        return `M ${x1} ${y1} C ${Math.round(x1 + dx)} ${Math.round(y1 + arcY)}, ${Math.round(x2 - dx)} ${Math.round(y2 + arcY)}, ${x2} ${y2}`;
      } else {
        const x1 = p1.cx, y1 = p1.botY, x2 = p2.cx, y2 = p2.topY;
        const spanY = Math.abs(y2 - y1);
        const dy = Math.max(46, spanY * 0.46);
        const arcX = (Math.abs(x2 - x1) < 20 && spanY > 140) ? 34 : 0;
        return `M ${x1} ${y1} C ${Math.round(x1 + arcX)} ${Math.round(y1 + dy)}, ${Math.round(x2 + arcX)} ${Math.round(y2 - dy)}, ${x2} ${y2}`;
      }
    }

    function resolveEdgeColor(e, isHot, activeId, isCross) {
      if (e.relation === 'prereq_or') return '#facc15';
      if (e.relation === 'ap_boost') return '#e879f9';
      if (isCross) return '#f472b6';
      if (isHot && activeId && e.source === activeId) return '#f97316';
      return '#38bdf8';
    }

    function applyHighlightState() {
      const visibleIds = state.visibleIds || new Set();
      const bridgeIds = state.bridgeIds || new Set();
      const bridgeOutIds = state.bridgeOutIds || new Set();
      const activeId = (state.hoveredId && visibleIds.has(state.hoveredId))
        ? state.hoveredId
        : ((state.selectedId && visibleIds.has(state.selectedId)) ? state.selectedId : null);
      const hasActive = Boolean(activeId);
      const lin = computeLineage(activeId);

      const { nodesEl: nodesLayer, svg } = getLayerParts(getActiveLayerKey());
      if (nodesLayer) {
        nodesLayer.querySelectorAll('.dag-node').forEach(el => {
          const nid = el.dataset.nodeId;
          el.classList.remove('selected', 'rel-up', 'rel-or', 'rel-ap', 'rel-down', 'dimmed');
          let oldPill = el.querySelector('.pill-top');
          if (oldPill) oldPill.remove();

          if (!hasActive) return;
          const isBridge = bridgeIds.has(nid);
          let pillHtml = '';
          if (nid === activeId) {
            el.classList.add('selected');
            const lbl = (state.hoveredId && nid === state.hoveredId && nid !== state.selectedId) ? t('pillHover') : t('pillSelected');
            pillHtml = `<span class="pill-top" style="color:#7dd3fc;border-color:#38bdf8;">${lbl}</span>`;
          } else if (lin.apSet.has(nid)) {
            el.classList.add('rel-ap');
            pillHtml = `<span class="pill-top" style="color:#f0abfc;border-color:#e879f9;">${t('pillApBoost')}</span>`;
          } else if (lin.orSet.has(nid)) {
            el.classList.add('rel-or');
            pillHtml = `<span class="pill-top" style="color:#fef08a;border-color:#facc15;">${t('pillOr')}</span>`;
          } else if (lin.downSet.has(nid)) {
            el.classList.add('rel-down');
            pillHtml = `<span class="pill-top" style="color:${bridgeOutIds.has(nid) ? '#fbcfe8' : '#fdba74'};border-color:${bridgeOutIds.has(nid) ? '#f472b6' : '#f97316'};">${bridgeOutIds.has(nid) ? t('pillCrossOut') : t('pillDown')}</span>`;
          } else if (lin.upSet.has(nid)) {
            el.classList.add('rel-up');
            pillHtml = `<span class="pill-top" style="color:#7dd3fc;border-color:#38bdf8;">${isBridge ? t('pillCrossIn') : t('pillAndIn')}</span>`;
          } else {
            el.classList.add('dimmed');
          }
          if (pillHtml) el.insertAdjacentHTML('afterbegin', pillHtml);
        });
      }

      // Update edges (promote hot edges to top of active SVG)
      if (svg) {
        const hotEls = [];
        svg.querySelectorAll('path.edge-path').forEach(p => {
          const src = p.dataset.source;
          const tgt = p.dataset.target;
          const isPrimary = p.dataset.primary === '1';
          const relation = p.dataset.relation;
          const isCross = p.dataset.cross === '1';
          const key = `${src}->${tgt}`;
          const isHot = hasActive && lin.activeEdgeKeys.has(key);
          const color = resolveEdgeColor({ source: src, target: tgt, relation }, isHot, activeId, isCross);
          p.setAttribute('stroke', color);

          if (isHot) {
            p.setAttribute('stroke-width', isPrimary ? '2.8' : '2.6');
            p.setAttribute('stroke-opacity', '0.96');
            p.setAttribute('filter', 'url(#edgeGlow)');
            hotEls.push(p);
          } else if (isPrimary) {
            p.setAttribute('stroke-width', hasActive ? '1.3' : '1.8');
            p.setAttribute('stroke-opacity', hasActive ? '0.10' : '0.46');
            p.removeAttribute('filter');
          } else {
            // Secondary / long-range / OR / cross-discipline edges stay quiet by default
            p.setAttribute('stroke-width', '1.2');
            p.setAttribute('stroke-opacity', hasActive ? '0.03' : '0.06');
            p.removeAttribute('filter');
          }
        });
        hotEls.forEach(p => svg.appendChild(p));
      }

      renderEdgeJumpPills();
    }

    const REMOTE_EDGE_DIST = 600;
    function truncateLabel(str, maxLen = 11) {
      if (!str) return '';
      return str.length > maxLen ? (str.slice(0, maxLen) + '…') : str;
    }

    function isPosOutsideViewport(p) {
      const vp = $('canvasViewport');
      const vw = (vp && vp.clientWidth) ? vp.clientWidth : 900;
      const vh = (vp && vp.clientHeight) ? vp.clientHeight : 600;
      const { x: tx, y: ty, scale } = state.transform;
      const sx = p.cx * scale + tx;
      const sy = p.cy * scale + ty;
      const margin = 48;
      return sx < margin || sx > vw - margin || sy < margin || sy > vh - margin;
    }

    function renderEdgeJumpPills() {
      const layer = $('edgeJumpLayer');
      if (!layer) return;
      const selId = state.selectedId;
      if (!selId || !state.visibleIds.has(selId)) {
        layer.innerHTML = '';
        return;
      }
      const lin = computeLineage(selId);
      const positions = state.nodePositions || {};
      const edges = state.visibleEdges || [];

      const remoteEdges = [];
      const seenKeys = new Set();
      edges.forEach(e => {
        const key = `${e.source}->${e.target}`;
        if (!lin.activeEdgeKeys.has(key) || seenKeys.has(key)) return;
        const p1 = positions[e.source], p2 = positions[e.target];
        if (!p1 || !p2) return;
        const dist = Math.hypot(p2.cx - p1.cx, p2.cy - p1.cy);
        const off1 = isPosOutsideViewport(p1);
        const off2 = isPosOutsideViewport(p2);
        if (dist >= REMOTE_EDGE_DIST || off1 || off2) {
          seenKeys.add(key);
          const isDirect = (e.source === selId || e.target === selId) ? 0 : 1;
          remoteEdges.push({ e, p1, p2, dist, isDirect });
        }
      });

      const PILL_H = 22, PILL_GAP = 4, EST_W = 148;
      const sideGroups = new Map();
      const pills = [];

      // 1) Cross-discipline bridge quick-jump pills (for selected bridge node OR linked bridge prereqs/follow-ups)
      const bridgeJumpTargets = new Set();
      if (!state.focusOnly) {
        if (state.bridgeIds.has(selId)) bridgeJumpTargets.add(selId);
        lin.upSet.forEach(id => { if (state.bridgeInIds.has(id)) bridgeJumpTargets.add(id); });
        lin.orSet.forEach(id => { if (state.bridgeInIds.has(id)) bridgeJumpTargets.add(id); });
        lin.apSet.forEach(id => { if (state.bridgeInIds.has(id)) bridgeJumpTargets.add(id); });
        lin.downSet.forEach(id => { if (state.bridgeOutIds.has(id)) bridgeJumpTargets.add(id); });
      }
      bridgeJumpTargets.forEach(bid => {
        const bn = NODE_MAP.get(bid);
        const bp = positions[bid];
        if (!bn || !bp || bn.area === state.area) return;
        const isLeft = state.bridgeInIds.has(bid);
        const areaLbl = getAreaLabel(bn.area);
        const bItem = {
          kind: 'cross-area',
          end: isLeft ? 'target' : 'source',
          fromId: selId,
          toId: bid,
          targetArea: bn.area,
          label: isLeft ? t('crossJumpLeft', { area: areaLbl }) : t('crossJumpRight', { area: areaLbl }),
          title: t('crossJumpTitle', { area: areaLbl, name: bn.name }),
          x: isLeft ? (bp.leftX - 8) : (bp.rightX + 8),
          baseY: bp.cy - PILL_H / 2,
          otherY: bp.cy,
          otherX: bp.cx,
          anchorKey: `${bid}:${isLeft ? 'L' : 'R'}`,
          isCross: true,
        };
        if (!sideGroups.has(bItem.anchorKey)) sideGroups.set(bItem.anchorKey, []);
        sideGroups.get(bItem.anchorKey).push(bItem);
        pills.push(bItem);
      });

      // 2) Long-distance same-canvas edge jump pills
      remoteEdges.sort((a, b) => a.isDirect - b.isDirect || b.dist - a.dist);
      const capped = remoteEdges.slice(0, 12);
      capped.forEach(({ e, p1, p2 }) => {
        const srcNode = NODE_MAP.get(e.source);
        const tgtNode = NODE_MAP.get(e.target);
        if (!srcNode || !tgtNode || !matchesMode(srcNode) || !matchesMode(tgtNode)) return;
        if (!state.visibleIds.has(e.source) || !state.visibleIds.has(e.target)) return;
        const isCross = Boolean(srcNode.area !== tgtNode.area && e.relation !== 'ap_boost');
        const edgeKey = `${e.source}->${e.target}`;

        const srcItem = {
          kind: 'edge',
          end: 'source',
          edgeKey,
          fromId: e.source,
          toId: e.target,
          label: `→ ${truncateLabel(tgtNode.name, 10)}`,
          title: t('jumpToTitle', { name: tgtNode.name }),
          x: p1.rightX + 8,
          baseY: p1.cy - PILL_H / 2,
          otherY: p2.cy,
          otherX: p2.cx,
          anchorKey: `${e.source}:R`,
          isCross
        };
        const tgtItem = {
          kind: 'edge',
          end: 'target',
          edgeKey,
          fromId: e.target,
          toId: e.source,
          label: `${t('backPillPrefix')}${truncateLabel(srcNode.name, 9)}`,
          title: t('backPillTitle', { name: srcNode.name }),
          x: p2.leftX - 8,
          baseY: p2.cy - PILL_H / 2,
          otherY: p1.cy,
          otherX: p1.cx,
          anchorKey: `${e.target}:L`,
          isCross
        };

        [srcItem, tgtItem].forEach(it => {
          if (!sideGroups.has(it.anchorKey)) sideGroups.set(it.anchorKey, []);
          sideGroups.get(it.anchorKey).push(it);
          pills.push(it);
        });
      });

      if (!pills.length) {
        layer.innerHTML = '';
        return;
      }

      sideGroups.forEach(list => {
        list.sort((a, b) => (a.kind === 'cross-area' ? -1 : 1) - (b.kind === 'cross-area' ? -1 : 1) || (a.otherY - b.otherY) || (a.otherX - b.otherX));
        const totalH = list.length * PILL_H + (list.length - 1) * PILL_GAP;
        list.forEach((it, idx) => {
          it.y = Math.round(it.baseY - (totalH - PILL_H) / 2 + idx * (PILL_H + PILL_GAP));
        });
      });

      const placed = [];
      pills.sort((a, b) => a.y - b.y || a.x - b.x);
      pills.forEach(it => {
        const xMin = it.end === 'target' ? (it.x - EST_W) : it.x;
        const xMax = it.end === 'target' ? it.x : (it.x + EST_W);
        let y = it.y;
        for (let guard = 0; guard < 16; guard++) {
          const hit = placed.find(b => !(xMax < b.xMin || xMin > b.xMax || (y + PILL_H + 2) <= b.y || y >= (b.y + PILL_H + 2)));
          if (!hit) break;
          y = hit.y + PILL_H + PILL_GAP;
        }
        it.y = Math.max(6, y);
        placed.push({ xMin, xMax, y: it.y });
      });

      layer.innerHTML = pills.map(it => {
        if (it.kind === 'cross-area') {
          return `<button class="edge-jump-pill bridge-area-pill end-${it.end} is-cross"
            type="button"
            data-cross-jump-from="${it.fromId}"
            data-cross-jump-area="${it.targetArea}"
            data-cross-jump-id="${it.toId}"
            title="${escapeHtml(it.title)}"
            style="left:${it.x}px;top:${it.y}px;">${escapeHtml(it.label)}</button>`;
        }
        return `<button class="edge-jump-pill end-${it.end}${it.isCross ? ' is-cross' : ''}"
          type="button"
          data-jump-from="${it.fromId}"
          data-jump-to="${it.toId}"
          data-edge-key="${it.edgeKey}"
          data-end="${it.end}"
          title="${escapeHtml(it.title)}"
          style="left:${it.x}px;top:${it.y}px;">${escapeHtml(it.label)}</button>`;
      }).join('');
    }

    function renderReturnBar() {
      const bar = $('floatingReturnBar');
      if (!bar) return;
      if (!state.navStack.length) {
        bar.classList.remove('open');
        bar.innerHTML = '';
        return;
      }
      const top = state.navStack[state.navStack.length - 1];
      const depthBadge = state.navStack.length > 1 ? `<span class="return-stack-badge">${state.navStack.length}</span>` : '';
      const areaPrefix = (top.area && top.area !== state.area) ? `${getAreaLabel(top.area)} · ` : '';
      bar.innerHTML = `
        <button class="return-jump-btn" id="btnNavReturn" type="button" title="${escapeHtml(t('returnBtnTitle'))}">
          <span>${t('returnPrefix')}${escapeHtml(areaPrefix)}${escapeHtml(truncateLabel(top.nodeName, 14))}</span>${depthBadge}
        </button>
        <button class="return-clear-btn" id="btnNavReturnClear" type="button" title="${escapeHtml(t('returnClearTitle'))}">✕</button>
      `;
      bar.classList.add('open');
    }

    function prepareDAGLayout(ctx = null) {
      const targetArea = (ctx && ctx.area) || state.area;
      const targetCat = (ctx && ctx.catFilter !== undefined) ? ctx.catFilter : state.catFilter;
      const targetFocus = (ctx && ctx.focusOnly !== undefined) ? ctx.focusOnly : state.focusOnly;
      const applyToState = !ctx || ctx.applyToState !== false;

      let visibleNodes = [];
      const bridgeIds = new Set();
      const bridgeInIds = new Set();
      const bridgeOutIds = new Set();

      if (applyToState) {
        if (state.selectedId && !matchesMode(NODE_MAP.get(state.selectedId))) {
          state.selectedId = null;
          state.focusOnly = false;
        }
        if (state.lastAnchorId && !matchesMode(NODE_MAP.get(state.lastAnchorId))) {
          state.lastAnchorId = null;
        }
      }
      if (targetFocus && state.selectedId && NODE_MAP.has(state.selectedId)) {
        const lin = computeLineage(state.selectedId);
        const subIds = new Set([state.selectedId, ...lin.upSet, ...lin.orSet, ...lin.apSet, ...lin.downSet]);
        visibleNodes = Array.from(subIds).map(id => NODE_MAP.get(id)).filter(n => matchesMode(n));
      } else if (targetArea === 'ascension') {
        const apIds = new Set(DB.nodes.filter(n => n.area === 'ascension' && matchesMode(n)).map(n => n.id));
        const connectedIds = new Set(apIds);
        DB.edges.forEach(e => {
          if (apIds.has(e.target) && matchesMode(NODE_MAP.get(e.source))) connectedIds.add(e.source);
          if (apIds.has(e.source) && matchesMode(NODE_MAP.get(e.target))) connectedIds.add(e.target);
        });
        visibleNodes = Array.from(connectedIds).map(id => NODE_MAP.get(id)).filter(n => matchesMode(n));
      } else {
        visibleNodes = DB.nodes.filter(n => n.area === targetArea && matchesMode(n));
        if (targetCat !== 'all') {
          visibleNodes = visibleNodes.filter(n => (n.catId || 'other') === targetCat);
        }
        // Symmetric persistent cross-discipline bridge columns:
        // Leftmost cross-discipline prerequisites (bridgeInIds) & rightmost cross-discipline unlocks (bridgeOutIds)
        const disciplineIds = new Set(visibleNodes.map(n => n.id));
        const addedIds = new Set(disciplineIds);
        const addBridgeIn = id => {
          if (!id || addedIds.has(id) || !NODE_MAP.has(id)) return;
          const bn = NODE_MAP.get(id);
          if (!matchesMode(bn)) return;
          bridgeInIds.add(id);
          bridgeIds.add(id);
          addedIds.add(id);
          visibleNodes.push(bn);
        };
        const addBridgeOut = id => {
          if (!id || addedIds.has(id) || !NODE_MAP.has(id)) return;
          const bn = NODE_MAP.get(id);
          if (!matchesMode(bn)) return;
          bridgeOutIds.add(id);
          bridgeIds.add(id);
          addedIds.add(id);
          visibleNodes.push(bn);
        };

        // 1) Leftmost cross-discipline prerequisites: ALL other-discipline techs / APs that feed into current discipline
        disciplineIds.forEach(tgtId => {
          (IN_EDGES.get(tgtId) || []).forEach(e => {
            const src = NODE_MAP.get(e.source);
            if (!src || src.area === targetArea) return;
            addBridgeIn(src.id);
          });
        });

        // 2) Rightmost cross-discipline unlocks: ALL other-discipline techs / APs directly unlocked by current discipline
        disciplineIds.forEach(srcId => {
          (OUT_EDGES.get(srcId) || []).forEach(e => {
            if (e.relation === 'ap_boost') return;
            const tgt = NODE_MAP.get(e.target);
            if (!tgt || tgt.area === targetArea) return;
            addBridgeOut(tgt.id);
          });
        });
      }

      const visibleIds = new Set(visibleNodes.map(n => n.id));
      const visibleEdges = DB.edges
        .filter(e => visibleIds.has(e.source) && visibleIds.has(e.target))
        .map(e => ({ ...e, isPrimary: false }));

      const bridgeKey = Array.from(bridgeInIds).sort().join(',') + '|' + Array.from(bridgeOutIds).sort().join(',');
      const layoutCacheKey = [
        state.lang,
        targetArea,
        state.empireMode,
        state.shipMode,
        targetCat,
        targetFocus ? '1' : '0',
        targetFocus ? (state.selectedId || '') : bridgeKey
      ].join('::');

      const cachedLayout = LAYOUT_CACHE.get(layoutCacheKey);
      if (cachedLayout) {
        PERF_STATS.layoutCacheHits++;
        if (applyToState) {
          state.visibleIds = new Set(cachedLayout.visibleIds);
          state.bridgeIds = new Set(cachedLayout.bridgeIds);
          state.bridgeInIds = new Set(cachedLayout.bridgeInIds);
          state.bridgeOutIds = new Set(cachedLayout.bridgeOutIds);
          state.visibleEdges = cachedLayout.visibleEdges;
          state.nodePositions = cachedLayout.positions;
          state.worldBounds = { ...cachedLayout.worldBounds };
          state.catLanes = cachedLayout.catLanes || [];
          const world = $('canvasWorld');
          if (world) {
            world.style.width = cachedLayout.worldW + 'px';
            world.style.height = cachedLayout.worldH + 'px';
          }
        }
        return cachedLayout;
      }
      PERF_STATS.layoutCacheMisses++;
      if (applyToState) {
        state.visibleIds = visibleIds;
        state.bridgeIds = bridgeIds;
        state.bridgeInIds = bridgeInIds;
        state.bridgeOutIds = bridgeOutIds;
        state.visibleEdges = visibleEdges;
      }
      let zonesHtml = '';
      let tiersHtml = '';
      let layoutCatLanes = [];

      // --- Step A: Strict Vanilla Tier (T0..T5) + Same-Tier Local Sub-Columns (no L6/L7!) ---
      const tierOf = n => Math.max(0, Math.min(5, Number(n && n.tier) || 0));
      const isAscensionView = targetArea === 'ascension' && !targetFocus;
      const usePartition = !isAscensionView && !targetFocus;

      const visInMap = new Map();
      const visOutMap = new Map();
      visibleNodes.forEach(n => { visInMap.set(n.id, []); visOutMap.set(n.id, []); });
      visibleEdges.forEach(e => {
        visInMap.get(e.target).push(e);
        visOutMap.get(e.source).push(e);
      });

      const bridgeInNodes = visibleNodes.filter(n => bridgeInIds.has(n.id));
      const bridgeOutNodes = visibleNodes.filter(n => bridgeOutIds.has(n.id));
      const regularNodes = visibleNodes.filter(n => !bridgeIds.has(n.id));

      let mainTreeNodes = regularNodes;
      let isolatedNodes = [];

      if (usePartition) {
        mainTreeNodes = [];
        isolatedNodes = [];
        regularNodes.forEach(n => {
          const hasVisIn = (visInMap.get(n.id) || []).length > 0;
          const hasVisOut = (visOutMap.get(n.id) || []).length > 0;
          const hasCrossIn = (IN_EDGES.get(n.id) || []).some(e => {
            if (e.relation === 'ap_boost') return false;
            const src = NODE_MAP.get(e.source);
            return src && src.area !== n.area;
          });
          if (hasVisIn || hasVisOut || hasCrossIn) {
            mainTreeNodes.push(n);
          } else {
            isolatedNodes.push(n);
          }
        });
      }

      const mainTreeIds = new Set(mainTreeNodes.map(n => n.id));
      const subColMap = new Map();
      visibleNodes.forEach(n => subColMap.set(n.id, 0));
      for (let iter = 0; iter < 10; iter++) {
        let changed = false;
        visibleEdges.forEach(e => {
          if (e.relation === 'ap_boost') return;
          if (!mainTreeIds.has(e.source) || !mainTreeIds.has(e.target)) return;
          const sn = NODE_MAP.get(e.source), tn = NODE_MAP.get(e.target);
          if (!sn || !tn) return;
          if (!targetFocus && sn.area !== tn.area) return;
          if (tierOf(sn) !== tierOf(tn)) return;
          const ss = subColMap.get(e.source) || 0;
          const st = subColMap.get(e.target) || 0;
          if (st <= ss) {
            subColMap.set(e.target, ss + 1);
            changed = true;
          }
        });
        if (!changed) break;
      }

      const rankOrderOf = id => {
        const nd = NODE_MAP.get(id);
        return tierOf(nd) * 100 + (subColMap.get(id) || 0);
      };
      const rankMap = new Map();
      visibleNodes.forEach(n => rankMap.set(n.id, tierOf(n)));

      // --- Step B: Primary Spanning Forest (strictly left-to-right within T0..T5 + subCol) ---
      const primaryParentMap = new Map(); // childId -> parentId
      const primaryChildrenMap = new Map(); // parentId -> childNode[]
      mainTreeNodes.forEach(n => primaryChildrenMap.set(n.id, []));

      mainTreeNodes.forEach(n => {
        const candidates = (visInMap.get(n.id) || []).filter(e => {
          if (e.relation !== 'prereq_and') return false;
          if (!mainTreeIds.has(e.source) || bridgeIds.has(e.source)) return false;
          const src = NODE_MAP.get(e.source);
          if (!src) return false;
          if (!state.focusOnly && src.area !== n.area) return false;
          if (!state.focusOnly && (src.catId || '') !== (n.catId || '')) return false;
          return rankOrderOf(e.source) < rankOrderOf(n.id);
        });
        if (!candidates.length) return;

        candidates.sort((a, b) => {
          const sa = NODE_MAP.get(a.source), sb = NODE_MAP.get(b.source);
          const rda = rankOrderOf(n.id) - rankOrderOf(a.source);
          const rdb = rankOrderOf(n.id) - rankOrderOf(b.source);
          if (rda !== rdb) return rda - rdb;
          const sameAreaA = sa.area === n.area ? 0 : 1;
          const sameAreaB = sb.area === n.area ? 0 : 1;
          if (sameAreaA !== sameAreaB) return sameAreaA - sameAreaB;
          const sameCatA = (sa.catId || '') === (n.catId || '') ? 0 : 1;
          const sameCatB = (sb.catId || '') === (n.catId || '') ? 0 : 1;
          if (sameCatA !== sameCatB) return sameCatA - sameCatB;
          return (tierOf(sb) - tierOf(sa)) || sa.id.localeCompare(sb.id);
        });

        const chosen = candidates[0];
        chosen.isPrimary = true;
        primaryParentMap.set(n.id, chosen.source);
        primaryChildrenMap.get(chosen.source).push(n);
      });

      // Subcategory ordering
      const getCatKey = n => (state.focusOnly ? n.area : (n.catId || n.area));
      const catCounts = new Map();
      regularNodes.forEach(n => {
        const ck = getCatKey(n);
        catCounts.set(ck, (catCounts.get(ck) || 0) + 1);
      });
      const catOrderList = Array.from(catCounts.entries())
        .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
        .map(([k]) => k);
      const catOrderMap = new Map(catOrderList.map((k, i) => [k, i]));

      // --- Step C: Layout Engine (Card size upgraded to 224x88 with 40x40 icons) ---
      const CARD_W = 224, CARD_H = 88, GAP_X = 32, GAP_Y = 26, RANK_GAP = 54, ZONE_GAP = 56, PAD_X = 40, TOP_PAD = 60;
      const positions = {};
      let worldW = 1200, worldH = 800;
      let colSpanHint = 92;

      if (!isAscensionView) {
        // Strict Horizontal T0 -> T5 Main Zones + Same-Tier Local Sub-Columns + Category Bands
        const COL_PAD_X = 14, COL_W = CARD_W + COL_PAD_X * 2, SUB_COL_GAP = 42, COL_GAP = 66;
        colSpanHint = COL_GAP + COL_PAD_X * 2;
        const H_TOP_PAD = 16, HEADER_H = 40, INNER_TOP = 28, CARD_GAP_Y = 16, CAT_GROUP_GAP = 32, LANE_PAD_Y = 12, BOTTOM_PAD = 24;
        const CAT_GUTTER_W = state.focusOnly ? 0 : 154;
        const CAT_GUTTER_GAP = CAT_GUTTER_W ? 16 : 0;

        // Build strict T0..T5 main zones (+ symmetric leftmost cross-discipline prereqs & rightmost unlocks)
        const columns = [];
        if (bridgeInNodes.length) {
          columns.push({
            key: '__bridge_in__',
            isBridge: true,
            bridgeSide: 'in',
            badge: t('zoneCrossInBadge'),
            title: t('zoneCrossInTitle'),
            numSubCols: 1,
            w: COL_W,
            nodes: bridgeInNodes.slice()
          });
        }
        const tierSet = new Set();
        mainTreeNodes.forEach(n => tierSet.add(tierOf(n)));
        isolatedNodes.forEach(n => tierSet.add(tierOf(n)));
        const allTiers = Array.from(tierSet).filter(t => t >= 0 && t <= 5).sort((a, b) => a - b);
        allTiers.forEach(tierNum => {
          const tierNodes = mainTreeNodes.filter(n => tierOf(n) === tierNum);
          let maxSub = 0;
          tierNodes.forEach(n => {
            const sc = subColMap.get(n.id) || 0;
            if (sc > maxSub) maxSub = sc;
          });
          const numSubCols = maxSub + 1;
          const zoneW = COL_PAD_X * 2 + numSubCols * CARD_W + (numSubCols - 1) * SUB_COL_GAP;
          columns.push({
            key: `tier_${tierNum}`,
            isBridge: false,
            rank: tierNum,
            tier: tierNum,
            badge: `T${tierNum}`,
            title: t('zoneTierTitle', { t: String(tierNum) }),
            numSubCols,
            w: zoneW,
            nodes: tierNodes
          });
        });
        if (bridgeOutNodes.length) {
          columns.push({
            key: '__bridge_out__',
            isBridge: true,
            bridgeSide: 'out',
            badge: t('zoneCrossOutBadge'),
            title: t('zoneCrossOutTitle'),
            numSubCols: 1,
            w: COL_W,
            nodes: bridgeOutNodes.slice()
          });
        }

        const colObjMap = new Map();
        const firstColX = PAD_X + CAT_GUTTER_W + CAT_GUTTER_GAP;
        let curX = firstColX;
        columns.forEach(col => {
          col.x = curX;
          if (!col.isBridge) {
            colObjMap.set(col.tier, col);
          }
          curX += col.w + COL_GAP;
        });
        const colsRightX = columns.length ? (curX - COL_GAP) : (firstColX + 1120);
        const mainAreaW = Math.max(1120, colsRightX - PAD_X);

        function getCardXForNode(node) {
          const t = tierOf(node);
          const sc = subColMap.get(node.id) || 0;
          const col = colObjMap.get(t);
          if (!col) return firstColX + COL_PAD_X;
          return col.x + COL_PAD_X + sc * (CARD_W + SUB_COL_GAP);
        }

        // Recursive subtree height computation (Reingold-Tilford style vertical clustering)
        const subHeightMap = new Map();
        const subSizeMap = new Map();
        function measureSubtree(node) {
          const kids = primaryChildrenMap.get(node.id) || [];
          kids.sort((a, b) => {
            const sa = (a.catId || '') === (node.catId || '') ? 0 : 1;
            const sb = (b.catId || '') === (node.catId || '') ? 0 : 1;
            if (sa !== sb) return sa - sb;
            const ra = rankOrderOf(a.id) - rankOrderOf(b.id);
            if (ra !== 0) return ra;
            return a.id.localeCompare(b.id);
          });
          if (!kids.length) {
            subHeightMap.set(node.id, CARD_H);
            subSizeMap.set(node.id, 1);
            return CARD_H;
          }
          let totalH = 0, totalSz = 1;
          kids.forEach((k, idx) => {
            totalH += measureSubtree(k);
            if (idx > 0) totalH += CARD_GAP_Y;
            totalSz += subSizeMap.get(k.id);
          });
          const h = Math.max(CARD_H, totalH);
          subHeightMap.set(node.id, h);
          subSizeMap.set(node.id, totalSz);
          return h;
        }

        const roots = mainTreeNodes.filter(n => !primaryParentMap.has(n.id));
        roots.forEach(r => measureSubtree(r));

        // Group roots by subcategory so related tech families cluster cleanly
        const rootsByCat = new Map();
        roots.forEach(r => {
          const ck = getCatKey(r);
          if (!rootsByCat.has(ck)) rootsByCat.set(ck, []);
          rootsByCat.get(ck).push(r);
        });
        const orderedCatKeys = Array.from(rootsByCat.keys()).sort((a, b) => {
          const ia = catOrderMap.has(a) ? catOrderMap.get(a) : 999;
          const ib = catOrderMap.has(b) ? catOrderMap.get(b) : 999;
          return ia - ib || a.localeCompare(b);
        });

        function placeSubtree(node, yStart) {
          const kids = primaryChildrenMap.get(node.id) || [];
          const x = getCardXForNode(node);
          let y = yStart;
          if (kids.length) {
            let cy = yStart;
            const childYs = [];
            kids.forEach(k => {
              const ky = placeSubtree(k, cy);
              childYs.push(ky);
              cy += subHeightMap.get(k.id) + CARD_GAP_Y;
            });
            y = Math.round((childYs[0] + childYs[childYs.length - 1]) / 2);
          }
          positions[node.id] = {
            x, y, w: CARD_W, h: CARD_H,
            cx: x + CARD_W / 2, cy: y + CARD_H / 2,
            leftX: x, rightX: x + CARD_W,
            topY: y, botY: y + CARD_H
          };
          return y;
        }

        let curY = H_TOP_PAD + HEADER_H + INNER_TOP;
        const catLanes = [];
        orderedCatKeys.forEach((ck, gIdx) => {
          if (gIdx > 0) curY += CAT_GROUP_GAP;
          const laneTop = curY - LANE_PAD_Y;
          const groupRoots = rootsByCat.get(ck);
          groupRoots.sort((a, b) => {
            const ra = rankOrderOf(a.id) - rankOrderOf(b.id);
            if (ra !== 0) return ra;
            const sza = (subSizeMap.get(b.id) || 1) - (subSizeMap.get(a.id) || 1);
            if (sza !== 0) return sza;
            return a.id.localeCompare(b.id);
          });
          let laneNodeCount = 0;
          groupRoots.forEach(r => {
            placeSubtree(r, curY);
            curY += subHeightMap.get(r.id) + CARD_GAP_Y;
            laneNodeCount += (subSizeMap.get(r.id) || 1);
          });
          const laneBottom = (curY - CARD_GAP_Y) + LANE_PAD_Y;
          const sample = groupRoots[0];
          const laneName = state.focusOnly
            ? (AREA_META[sample.area]?.label || ck)
            : (sample.cat || AREA_META[sample.area]?.label || ck);
          const laneColor = state.focusOnly
            ? (AREA_META[sample.area]?.color || '#38bdf8')
            : getCategoryColor(ck, sample.area);
          catLanes.push({
            key: ck,
            name: laneName,
            color: laneColor,
            count: laneNodeCount,
            top: laneTop,
            height: Math.max(CARD_H + LANE_PAD_Y * 2, laneBottom - laneTop)
          });
        });

        // Place leftmost cross-discipline prerequisite bridge nodes
        let bridgeInBottomY = H_TOP_PAD + HEADER_H + INNER_TOP;
        if (bridgeInNodes.length) {
          const bCol = columns.find(c => c.bridgeSide === 'in');
          bridgeInNodes.sort((a, b) => (a.area || '').localeCompare(b.area || '') || a.tier - b.tier || a.id.localeCompare(b.id));
          let by = H_TOP_PAD + HEADER_H + INNER_TOP;
          const anchorPos = (state.selectedId && positions[state.selectedId])
            ? positions[state.selectedId]
            : ((state.lastAnchorId && positions[state.lastAnchorId]) ? positions[state.lastAnchorId] : null);
          if (anchorPos) {
            const totalBH = bridgeInNodes.length * CARD_H + (bridgeInNodes.length - 1) * CARD_GAP_Y;
            by = Math.max(H_TOP_PAD + HEADER_H + INNER_TOP, Math.round(anchorPos.cy - totalBH / 2));
          }
          bridgeInNodes.forEach(bn => {
            const bx = bCol.x + COL_PAD_X;
            positions[bn.id] = {
              x: bx, y: by, w: CARD_W, h: CARD_H,
              cx: bx + CARD_W / 2, cy: by + CARD_H / 2,
              leftX: bx, rightX: bx + CARD_W,
              topY: by, botY: by + CARD_H
            };
            by += CARD_H + CARD_GAP_Y;
          });
          bridgeInBottomY = by;
        }

        // Place rightmost cross-discipline unlock bridge nodes (sorted by source vertical barycenter, strictly zero overlap)
        let bridgeOutBottomY = H_TOP_PAD + HEADER_H + INNER_TOP;
        if (bridgeOutNodes.length) {
          const bOutCol = columns.find(c => c.bridgeSide === 'out');
          const minTopY = H_TOP_PAD + HEADER_H + INNER_TOP;
          const baryMap = new Map();
          bridgeOutNodes.forEach(bn => {
            const srcYs = (visInMap.get(bn.id) || [])
              .map(e => positions[e.source])
              .filter(Boolean)
              .map(p => p.cy);
            const avgY = srcYs.length
              ? (srcYs.reduce((acc, v) => acc + v, 0) / srcYs.length)
              : minTopY;
            baryMap.set(bn.id, avgY);
          });
          bridgeOutNodes.sort((a, b) => {
            const dy = (baryMap.get(a.id) || 0) - (baryMap.get(b.id) || 0);
            if (Math.abs(dy) > 0.5) return dy;
            return (a.area || '').localeCompare(b.area || '') || a.tier - b.tier || a.id.localeCompare(b.id);
          });
          let by = minTopY;
          bridgeOutNodes.forEach(bn => {
            const bx = bOutCol.x + COL_PAD_X;
            const idealY = Math.round((baryMap.get(bn.id) || minTopY) - CARD_H / 2);
            const y = Math.max(by, idealY);
            positions[bn.id] = {
              x: bx, y, w: CARD_W, h: CARD_H,
              cx: bx + CARD_W / 2, cy: y + CARD_H / 2,
              leftX: bx, rightX: bx + CARD_W,
              topY: y, botY: y + CARD_H
            };
            by = y + CARD_H + CARD_GAP_Y;
          });
          bridgeOutBottomY = by;
        }

        const mainColH = Math.max(HEADER_H + 160, Math.max(curY, bridgeInBottomY, bridgeOutBottomY) - H_TOP_PAD - CARD_GAP_Y + BOTTOM_PAD);

        // Lower section: Isolated Techs strictly aligned to upper T0~T5 tier columns & grouped by category
        let isoHtml = '';
        let totalBottomY = H_TOP_PAD + mainColH + 24;
        if (isolatedNodes.length) {
          const ISO_HEADER_H = 40, ISO_COL_TOP_GAP = 14, ISO_COL_HEADER_H = 30, ISO_INNER_TOP = 12;
          const ISO_BADGE_H = 20, ISO_BADGE_GAP = 6, ISO_CARD_GAP_Y = 12, ISO_CAT_GAP = 14, ISO_COL_PAD_B = 16, ISO_PAD_B = 18;
          const isoTop = H_TOP_PAD + mainColH + 34;

          const isoByTier = new Map();
          isolatedNodes.forEach(n => {
            const t = n.tier;
            if (!isoByTier.has(t)) isoByTier.set(t, []);
            isoByTier.get(t).push(n);
          });

          const isoTiers = Array.from(isoByTier.keys()).sort((a, b) => a - b);
          const isoColMetas = [];
          const isoBadgeHtmls = [];
          let maxIsoColH = ISO_COL_HEADER_H + ISO_INNER_TOP + CARD_H + ISO_COL_PAD_B;

          isoTiers.forEach(t => {
            const colObj = colObjMap.get(t);
            const colLeft = colObj ? colObj.x : firstColX;
            const colWCur = colObj ? colObj.w : COL_W;
            const cardX = colObj ? (colObj.x + COL_PAD_X) : (firstColX + COL_PAD_X);
            const list = isoByTier.get(t);

            // Group by category inside each tier column
            const byCat = new Map();
            list.forEach(n => {
              const ck = getCatKey(n);
              if (!byCat.has(ck)) byCat.set(ck, []);
              byCat.get(ck).push(n);
            });
            const tierCatKeys = Array.from(byCat.keys()).sort((a, b) => {
              const ia = catOrderMap.has(a) ? catOrderMap.get(a) : 999;
              const ib = catOrderMap.has(b) ? catOrderMap.get(b) : 999;
              return ia - ib || a.localeCompare(b);
            });

            const colStartY = isoTop + ISO_HEADER_H + ISO_COL_TOP_GAP;
            let cy = colStartY + ISO_COL_HEADER_H + ISO_INNER_TOP;

            tierCatKeys.forEach((ck, cIdx) => {
              if (cIdx > 0) cy += ISO_CAT_GAP;
              const group = byCat.get(ck);
              group.sort((a, b) => a.id.localeCompare(b.id));
              const sample = group[0];
              const catName = sample.cat || AREA_META[sample.area]?.label || ck;
              const catColor = CAT_COLORS[ck] || AREA_META[sample.area]?.color || '#94a3b8';

              isoBadgeHtmls.push(`
                <div class="iso-cat-badge" data-iso-tier="${t}" data-iso-cat="${ck}" style="left:${cardX}px;top:${cy}px;color:${catColor};border-color:${catColor}44;">
                  <span style="width:6px;height:6px;border-radius:50%;background:${catColor};"></span>
                  <span>${catName} (${group.length})</span>
                </div>
              `);
              cy += ISO_BADGE_H + ISO_BADGE_GAP;

              group.forEach((n, idx) => {
                if (idx > 0) cy += ISO_CARD_GAP_Y;
                positions[n.id] = {
                  x: cardX, y: cy, w: CARD_W, h: CARD_H,
                  cx: cardX + CARD_W / 2, cy: cy + CARD_H / 2,
                  leftX: cardX, rightX: cardX + CARD_W,
                  topY: cy, botY: cy + CARD_H
                };
                cy += CARD_H;
              });
            });

            const colH = Math.max(ISO_COL_HEADER_H + ISO_INNER_TOP + CARD_H + ISO_COL_PAD_B, cy - colStartY + ISO_COL_PAD_B);
            if (colH > maxIsoColH) maxIsoColH = colH;
            isoColMetas.push({ tier: t, x: colLeft, w: colWCur, y: colStartY, count: list.length });
          });

          const isoZoneW = mainAreaW;
          const isoZoneH = ISO_HEADER_H + ISO_COL_TOP_GAP + maxIsoColH + ISO_PAD_B;
          const isoColHtml = isoColMetas.map(c => `
            <div class="iso-tier-col" data-iso-col-tier="${c.tier}" style="left:${c.x}px;top:${c.y}px;width:${c.w}px;height:${maxIsoColH}px;">
              <div class="iso-tier-col-header">
                <span class="rank-col-badge">T${c.tier}</span>
                <span>${t('zoneTierTitle', { t: c.tier })}</span>
                <span style="font-family:var(--font-mono);font-size:10px;color:var(--text-muted);margin-left:auto;">${t('countItems', { n: c.count })}</span>
              </div>
            </div>
          `).join('');

          isoHtml = `
            <div class="isolated-zone" data-zone="isolated" style="left:${PAD_X}px;top:${isoTop}px;width:${isoZoneW}px;height:${isoZoneH}px;">
              <div class="isolated-zone-header">
              <span class="isolated-zone-badge">${t('isolatedBadge')}</span>
              <span>${t('isolatedTitle')}</span>
              <span style="font-family:var(--font-mono);font-size:10.5px;color:var(--text-muted);margin-left:auto;">${t('countItems', { n: isolatedNodes.length })}</span>
              </div>
            </div>
          ` + isoColHtml + isoBadgeHtmls.join('');

          worldW = Math.max(1200, PAD_X + isoZoneW + PAD_X);
          totalBottomY = isoTop + isoZoneH + 30;
        } else {
          worldW = Math.max(1200, PAD_X + mainAreaW + PAD_X);
        }

        worldH = Math.max(760, totalBottomY);
        if (applyToState) {
          state.worldBounds = { width: worldW, height: worldH };
          const world = $('canvasWorld');
          if (world) { world.style.width = worldW + 'px'; world.style.height = worldH + 'px'; }
        }

        const laneLeft = PAD_X;
        const laneW = Math.max(960, colsRightX - laneLeft + 10);
        layoutCatLanes = catLanes.map(lane => ({ ...lane, left: laneLeft }));
        zonesHtml = catLanes.map(lane => {
          const bgGrad = `linear-gradient(90deg, ${hexToRgba(lane.color, 0.14)} 0%, ${hexToRgba(lane.color, 0.06)} 22%, ${hexToRgba(lane.color, 0.035)} 100%)`;
          const wmSize = Math.min(132, Math.max(48, Math.round(lane.height * 0.20)));
          const wmCopies = laneW > 1800 ? 3 : 2;
          const wmHtml = `<div class="cat-lane-watermark">${Array.from({ length: wmCopies }, () => `<span class="cat-lane-wm-text" style="font-size:${wmSize}px;color:${lane.color};">${escapeHtml(lane.name)}</span>`).join('')}</div>`;
          const headerHtml = CAT_GUTTER_W > 0 ? `
            <div class="cat-lane-header" data-cat-lane-header="${lane.key}" style="width:${CAT_GUTTER_W - 22}px;border-color:${hexToRgba(lane.color, 0.48)};">
              <div class="cat-lane-title" style="color:${lane.color};" title="${escapeHtml(lane.name)}">
                <span class="cat-lane-dot" style="background:${lane.color};box-shadow:0 0 8px ${hexToRgba(lane.color, 0.6)};"></span>
                <span style="overflow:hidden;text-overflow:ellipsis;">${lane.name}</span>
              </div>
              <div class="cat-lane-count">${t('countTechs', { n: lane.count })}</div>
            </div>
          ` : `
            <span class="cat-lane-tag" style="color:${lane.color};border-color:${hexToRgba(lane.color, 0.42)};">
              <span style="width:7px;height:7px;border-radius:50%;background:${lane.color};"></span>${lane.name} · ${lane.count}
            </span>
          `;
          return `
            <div class="cat-lane" data-cat-lane="${lane.key}" style="left:${laneLeft}px;top:${lane.top}px;width:${laneW}px;height:${lane.height}px;background:${bgGrad};border-left-color:${lane.color};border-top-color:${hexToRgba(lane.color, 0.24)};border-bottom-color:${hexToRgba(lane.color, 0.16)};border-right-color:${hexToRgba(lane.color, 0.14)};">
              ${wmHtml}
              ${headerHtml}
            </div>
          `;
        }).join('') + isoHtml;

        tiersHtml = columns.map(col => {
          let subDivHtml = '';
          if (!col.isBridge && col.numSubCols > 1) {
            for (let sc = 1; sc < col.numSubCols; sc++) {
              const divX = COL_PAD_X + sc * CARD_W + (sc - 1) * SUB_COL_GAP + Math.round(SUB_COL_GAP / 2);
              subDivHtml += `<div class="rank-subcol-divider" style="left:${divX}px;"></div>`;
            }
          }
          const subTag = (!col.isBridge && col.numSubCols > 1)
            ? `<span style="font-family:var(--font-mono);font-size:10px;color:var(--text-muted);">${t('subCols', { n: col.numSubCols })}</span>`
            : '';
          return `
            <div class="rank-col${col.isBridge ? (col.bridgeSide === 'out' ? ' is-bridge is-bridge-out' : ' is-bridge is-bridge-in') : ''}" data-rank-col="${col.isBridge ? ('bridge-' + col.bridgeSide) : col.tier}" data-subcols="${col.numSubCols || 1}" style="left:${col.x}px;top:${H_TOP_PAD}px;width:${col.w}px;height:${mainColH}px;">
              <div class="rank-col-header">
                <span class="rank-col-badge">${col.badge}</span>
                <span>${col.title}</span>
                ${subTag}
                <span style="font-family:var(--font-mono);font-size:10.5px;color:var(--text-muted);margin-left:auto;">${t('countItems', { n: col.nodes.length })}</span>
              </div>
              ${subDivHtml}
            </div>
          `;
        }).join('');
      } else {
        // Ascension Grid Layout (kept strictly for Ascension Perks view)
        const ranks = Array.from(new Set(visibleNodes.map(n => rankMap.get(n.id)))).sort((a, b) => a - b);

        const zonesMap = new Map();
        visibleNodes.forEach(n => {
          const zKey = n.catId || n.area;
          const zName = n.cat || AREA_META[n.area]?.label || zKey;
          const zColor = CAT_COLORS[zKey] || AREA_META[n.area]?.color || '#38bdf8';
          if (!zonesMap.has(zKey)) zonesMap.set(zKey, { key: zKey, name: zName, color: zColor, nodes: [] });
          zonesMap.get(zKey).nodes.push(n);
        });
        const zones = Array.from(zonesMap.values()).sort((a, b) => b.nodes.length - a.nodes.length);

        const MAX_COLS_PER_ZONE = 4;
        const zoneMeta = zones.map(z => {
          const byRank = new Map();
          ranks.forEach(r => byRank.set(r, []));
          z.nodes.forEach(n => byRank.get(rankMap.get(n.id)).push(n));
          ranks.forEach(r => byRank.get(r).sort((a, b) => a.id.localeCompare(b.id)));
          const maxInRank = Math.max(1, ...Array.from(byRank.values()).map(arr => arr.length));
          const cols = Math.min(MAX_COLS_PER_ZONE, maxInRank);
          const width = cols * CARD_W + (cols - 1) * GAP_X + 32;
          return { ...z, byRank, cols, width };
        });

        const rankHeights = new Map();
        ranks.forEach(r => {
          const maxRows = Math.max(1, ...zoneMeta.map(z => Math.ceil((z.byRank.get(r).length || 0) / z.cols)));
          rankHeights.set(r, maxRows * (CARD_H + GAP_Y) + 32);
        });

        let curX = PAD_X;
        zoneMeta.forEach(z => { z.x = curX; curX += z.width + ZONE_GAP; });
        const upperW = Math.max(1200, (zoneMeta.length ? curX - ZONE_GAP : PAD_X) + PAD_X);

        let curY = TOP_PAD;
        const rankYMap = new Map();
        ranks.forEach(r => { rankYMap.set(r, curY); curY += rankHeights.get(r) + RANK_GAP; });
        const upperH = Math.max(420, curY);

        zoneMeta.forEach(z => {
          ranks.forEach(r => {
            const list = z.byRank.get(r);
            const baseY = rankYMap.get(r) + 28;
            list.forEach((n, idx) => {
              const col = idx % z.cols;
              const row = Math.floor(idx / z.cols);
              const x = z.x + 16 + col * (CARD_W + GAP_X);
              const y = baseY + row * (CARD_H + GAP_Y);
              positions[n.id] = {
                x, y, w: CARD_W, h: CARD_H,
                cx: x + CARD_W / 2, cy: y + CARD_H / 2,
                leftX: x, rightX: x + CARD_W,
                topY: y, botY: y + CARD_H
              };
            });
          });
        });

        worldW = upperW;
        worldH = Math.max(800, upperH + 30);
        if (applyToState) {
          state.worldBounds = { width: worldW, height: worldH };
          const world = $('canvasWorld');
          if (world) { world.style.width = worldW + 'px'; world.style.height = worldH + 'px'; }
        }

        zonesHtml = zoneMeta.map(z => `
          <div class="cat-zone" style="left:${z.x}px;width:${z.width}px;height:${upperH - 18}px;background:${z.color}0a;border-color:${z.color}2e;">
            <div class="cat-zone-header" style="color:${z.color};">
              <span style="width:8px;height:8px;border-radius:50%;background:${z.color};"></span>
              <span>${escapeHtml(z.name)}</span>
              <span style="font-family:var(--font-mono);font-size:10.5px;color:var(--text-muted);margin-left:auto;">${t('countItems', { n: z.nodes.length })}</span>
            </div>
          </div>
        `).join('');

        tiersHtml = ranks.map(r => {
          const label = r <= 5 ? t('levelMain', { r }) : t('levelDeep', { r });
          return `
            <div class="tier-band" style="top:${rankYMap.get(r)}px;width:${worldW - 32}px;height:${rankHeights.get(r)}px;">
              <div class="tier-band-label"><span class="tier-badge">L${r}</span><span>${label}</span></div>
            </div>
          `;
        }).join('');
      }
      if (applyToState) {
        state.nodePositions = positions;
        state.catLanes = layoutCatLanes;
      }
      const layout = {
        catLanes: layoutCatLanes,
        cacheKey: layoutCacheKey,
        area: targetArea,
        visibleNodes,
        visibleIds: Array.from(visibleIds),
        bridgeIds: Array.from(bridgeIds),
        bridgeInIds: Array.from(bridgeInIds),
        bridgeOutIds: Array.from(bridgeOutIds),
        visibleEdges,
        positions,
        worldW,
        worldH,
        worldBounds: { width: worldW, height: worldH },
        isAscensionView,
        colSpanHint,
        zonesHtml,
        tiersHtml
      };
      if (LAYOUT_CACHE.size > 32) {
        const oldestKey = LAYOUT_CACHE.keys().next().value;
        LAYOUT_CACHE.delete(oldestKey);
      }
      LAYOUT_CACHE.set(layoutCacheKey, layout);
      return layout;
    }

    function renderDAGEdges(layout, targetSvg = null) {
      const { visibleEdges, positions, worldW, worldH, isAscensionView, colSpanHint } = layout;
      const svg = targetSvg || getLayerParts(getActiveLayerKey()).svg;
      if (!svg) return;
      svg.setAttribute('width', worldW);
      svg.setAttribute('height', worldH);
      const secPaths = [], priPaths = [];

      visibleEdges.forEach(e => {
        const p1 = positions[e.source], p2 = positions[e.target];
        if (!p1 || !p2) return;
        const srcNode = NODE_MAP.get(e.source);
        const tgtNode = NODE_MAP.get(e.target);
        const isCross = Boolean(srcNode && tgtNode && srcNode.area !== tgtNode.area && e.relation !== 'ap_boost');
        const useOrtho = Boolean(e.isPrimary) && !isAscensionView;
        const d = useOrtho
          ? buildOrthoPath(p1, p2, colSpanHint)
          : buildBezierPath(p1, p2, isAscensionView);

        let dash = '';
        if (e.relation === 'prereq_or') dash = 'stroke-dasharray="7 4"';
        else if (e.relation === 'ap_boost') dash = 'stroke-dasharray="5 4"';

        const color = resolveEdgeColor(e, false, null, isCross);
        const pathEl = `<path class="edge-path" data-source="${e.source}" data-target="${e.target}" data-primary="${useOrtho ? '1' : '0'}" data-relation="${e.relation}" data-cross="${isCross ? '1' : '0'}" d="${d}" fill="none" stroke="${color}" stroke-width="${useOrtho ? '1.8' : '1.2'}" stroke-opacity="${useOrtho ? '0.46' : '0.06'}" stroke-linecap="round" stroke-linejoin="round" ${dash} />`;
        if (useOrtho) priPaths.push(pathEl);
        else secPaths.push(pathEl);
      });

      svg.innerHTML = secPaths.join('') + priPaths.join('');
    }

    function buildNodeCardHtml(n, positions, bridgeSet) {
      const pos = positions[n.id];
      if (!pos) return '';
      const am = AREA_META[n.area] || AREA_META.engineering;
      const catColor = CAT_COLORS[n.catId] || am.color;
      const isBridge = bridgeSet.has(n.id);

      let cls = `dag-node area-${n.area || 'engineering'}`;
      if (isBridge) cls += ' is-bridge';
      if (n.kind === 'ascension') cls += ' kind-asc';
      if (n.rare) cls += ' is-rare';
      if (n.dangerous) cls += ' is-dangerous';

      const bldMore = n.blds && n.blds.length > 1 ? t('cardUnlockBldMore', { n: state.lang !== 'zh' ? n.blds.length - 1 : n.blds.length }) : '';
      const uMore = n.unlocks && n.unlocks.length > 1 ? t('cardUnlockItemMore', { n: state.lang !== 'zh' ? n.unlocks.length - 1 : n.unlocks.length }) : '';
      const effSummary = (n.eff && n.eff.length)
        ? n.eff[0]
        : (n.blds && n.blds.length
            ? `${t('cardUnlockBld', { name: n.blds[0].name })}${bldMore}`
            : (n.unlocks && n.unlocks.length
                ? `${t('cardUnlockItem', { type: n.unlocks[0].type, name: n.unlocks[0].name })}${uMore}`
                : (n.desc || t('cardFallbackDesc'))));

      const rarityTag = n.dangerous
        ? `<span class="node-tag" style="background:rgba(244,63,94,0.22);color:#fda4af;">${t('tagDangerous')}</span>`
        : (n.rare ? `<span class="node-tag" style="background:rgba(168,85,247,0.22);color:#e9d5ff;">${t('tagRare')}</span>` : '');

      const costText = n.cost > 0 ? n.cost.toLocaleString() : (n.kind === 'ascension' ? t('costAsc') : t('costStart'));
      return `<div class="${cls}" data-node-id="${n.id}" style="left:${pos.x}px;top:${pos.y}px;${isBridge ? 'border-style:dashed;' : ''}"><div class="node-head">${iconImgHtml(n.icon, 'node-icon')}<div class="node-head-text"><div class="node-name" title="${escapeHtml(n.name)}">${n.rare ? '★ ' : ''}${n.dangerous ? '☠ ' : ''}${escapeHtml(n.name)}</div><div class="node-eff" title="${escapeHtml(effSummary)}">${escapeHtml(effSummary)}</div></div></div><div class="node-meta"><span class="node-tag" style="background:${catColor}22;color:${catColor};max-width:115px;overflow:hidden;text-overflow:ellipsis;">${isBridge ? am.label + '·' : ''}${escapeHtml(n.cat || am.label)} · T${n.tier}</span><span style="display:inline-flex;align-items:center;gap:3px;flex-wrap:wrap;justify-content:flex-end;">${renderModeBadges(n, true)}${rarityTag}<span style="font-family:var(--font-mono);color:var(--text-muted);">${costText}</span></span></div></div>`;
    }

    function htmlToFragment(html) {
      if (typeof document !== 'undefined' && document.createElement) {
        const tpl = document.createElement('template');
        tpl.innerHTML = html;
        if (tpl.content) {
          const frag = document.createDocumentFragment();
          frag.appendChild(tpl.content);
          return frag;
        }
      }
      return null;
    }

    function mountDAGNodesSync(layout, targetNodesEl = null) {
      const { visibleNodes, positions, bridgeIds } = layout;
      const bridgeSet = new Set(bridgeIds);
      const htmlArr = new Array(visibleNodes.length);
      for (let i = 0; i < visibleNodes.length; i++) {
        htmlArr[i] = buildNodeCardHtml(visibleNodes[i], positions, bridgeSet);
      }
      const nodesEl = targetNodesEl || getLayerParts(getActiveLayerKey()).nodesEl;
      if (!nodesEl) return;
      const frag = htmlToFragment(htmlArr.join(''));
      if (frag) {
        nodesEl.textContent = '';
        nodesEl.appendChild(frag);
      } else {
        nodesEl.innerHTML = htmlArr.join('');
      }
    }

    async function mountDAGNodesChunked(layout, onProgress, targetNodesEl = null, shouldCancel = null) {
      const { visibleNodes, positions, bridgeIds } = layout;
      const bridgeSet = new Set(bridgeIds);
      const nodesEl = targetNodesEl || getLayerParts(getActiveLayerKey()).nodesEl;
      if (!nodesEl) return false;
      nodesEl.textContent = '';
      const total = visibleNodes.length;
      if (!total) return true;
      const CHUNK = 80;
      for (let start = 0; start < total; start += CHUNK) {
        if (shouldCancel && shouldCancel()) return false;
        const end = Math.min(total, start + CHUNK);
        const parts = [];
        for (let i = start; i < end; i++) {
          parts.push(buildNodeCardHtml(visibleNodes[i], positions, bridgeSet));
        }
        const frag = htmlToFragment(parts.join(''));
        if (frag) nodesEl.appendChild(frag);
        else nodesEl.insertAdjacentHTML('beforeend', parts.join(''));
        if (onProgress) onProgress(end / total);
        if (end < total) await nextFrame();
      }
      return true;
    }

    function finishDAGRender(fitMode = 'none') {
      applyHighlightState();
      if (fitMode === 'fit') fitToScreen();
      else if (fitMode === 'center') centerOnNode(state.selectedId, false);
      else if (fitMode === 'smooth-center') centerOnNode(state.selectedId, true);
      else applyTransform();
    }

    function renderDAG(fitMode = 'none') {
      const layerKey = getActiveLayerKey();
      const rec = AREA_LAYER_STATE[layerKey];
      const layout = prepareDAGLayout({ area: state.area, catFilter: state.catFilter, focusOnly: state.focusOnly, applyToState: true });
      const parts = getLayerParts(layerKey);

      if (!rec.dirty && rec.cacheKey === layout.cacheKey && rec.layout && parts.nodesEl && parts.nodesEl.childNodes.length >= 0) {
        // Zero-rebuild Keep-Alive hit! Only flip display: block/none and sync bounds
        PERF_STATS.layerReuseHits++;
        const world = $('canvasWorld');
        if (world) {
          world.style.width = layout.worldW + 'px';
          world.style.height = layout.worldH + 'px';
        }
        showOnlyLayer(layerKey);
        finishDAGRender(fitMode);
        return;
      }

      if (parts.zonesEl) parts.zonesEl.innerHTML = layout.zonesHtml;
      if (parts.tiersEl) parts.tiersEl.innerHTML = layout.tiersHtml;
      mountDAGNodesSync(layout, parts.nodesEl);
      renderDAGEdges(layout, parts.svg);
      rec.cacheKey = layout.cacheKey;
      rec.dirty = false;
      rec.layout = layout;
      rec.buildCount++;
      PERF_STATS.layerBuilds++;
      showOnlyLayer(layerKey);
      finishDAGRender(fitMode);
    }

    function scheduleIdlePrerender(delayMs = 300) {
      const gen = ++_idlePrerenderGen;
      const runIdle = fn => {
        if (typeof requestIdleCallback === 'function') {
          requestIdleCallback(() => fn(), { timeout: 1500 });
        } else {
          setTimeout(fn, 120);
        }
      };
      setTimeout(() => {
        if (gen !== _idlePrerenderGen) return;
        const targets = KEEP_ALIVE_AREAS.filter(a => a !== state.area && AREA_LAYER_STATE[a].dirty);
        if (!targets.length) return;
        let idx = 0;
        const nextArea = () => {
          if (gen !== _idlePrerenderGen || idx >= targets.length) return;
          const area = targets[idx++];
          runIdle(async () => {
            if (gen !== _idlePrerenderGen) return;
            const rec = AREA_LAYER_STATE[area];
            if (!rec.dirty) { nextArea(); return; }
            const layout = prepareDAGLayout({ area, catFilter: 'all', focusOnly: false, applyToState: false });
            const parts = getLayerParts(area);
            if (!parts.root) { nextArea(); return; }
            if (parts.zonesEl) parts.zonesEl.innerHTML = layout.zonesHtml;
            if (parts.tiersEl) parts.tiersEl.innerHTML = layout.tiersHtml;
            const ok = await mountDAGNodesChunked(layout, null, parts.nodesEl, () => gen !== _idlePrerenderGen);
            if (!ok || gen !== _idlePrerenderGen) return;
            renderDAGEdges(layout, parts.svg);
            rec.cacheKey = layout.cacheKey;
            rec.dirty = false;
            rec.layout = layout;
            rec.buildCount++;
            PERF_STATS.layerBuilds++;
            PERF_STATS.idlePrerenders++;
            nextArea();
          });
        };
        nextArea();
      }, delayMs);
    }

    const ETHIC_AXIS_MAP = {
      ethic_militarist: { axis: 'mil_pac', label: '军国/和平轴', labelEn: 'Militarist / Pacifist' },
      ethic_fanatic_militarist: { axis: 'mil_pac', label: '军国/和平轴', labelEn: 'Militarist / Pacifist' },
      ethic_absolute_militarist: { axis: 'mil_pac', label: '军国/和平轴', labelEn: 'Militarist / Pacifist' },
      ethic_pacifist: { axis: 'mil_pac', label: '军国/和平轴', labelEn: 'Militarist / Pacifist' },
      ethic_fanatic_pacifist: { axis: 'mil_pac', label: '军国/和平轴', labelEn: 'Militarist / Pacifist' },
      ethic_absolute_pacifist: { axis: 'mil_pac', label: '军国/和平轴', labelEn: 'Militarist / Pacifist' },
      ethic_materialist: { axis: 'mat_spi', label: '唯物/唯心轴', labelEn: 'Materialist / Spiritualist' },
      ethic_fanatic_materialist: { axis: 'mat_spi', label: '唯物/唯心轴', labelEn: 'Materialist / Spiritualist' },
      ethic_absolute_materialist: { axis: 'mat_spi', label: '唯物/唯心轴', labelEn: 'Materialist / Spiritualist' },
      ethic_spiritualist: { axis: 'mat_spi', label: '唯物/唯心轴', labelEn: 'Materialist / Spiritualist' },
      ethic_fanatic_spiritualist: { axis: 'mat_spi', label: '唯物/唯心轴', labelEn: 'Materialist / Spiritualist' },
      ethic_absolute_spiritualist: { axis: 'mat_spi', label: '唯物/唯心轴', labelEn: 'Materialist / Spiritualist' },
      ethic_xenophile: { axis: 'xeno', label: '亲外/排外轴', labelEn: 'Xenophile / Xenophobe' },
      ethic_fanatic_xenophile: { axis: 'xeno', label: '亲外/排外轴', labelEn: 'Xenophile / Xenophobe' },
      ethic_absolute_xenophile: { axis: 'xeno', label: '亲外/排外轴', labelEn: 'Xenophile / Xenophobe' },
      ethic_xenophobe: { axis: 'xeno', label: '亲外/排外轴', labelEn: 'Xenophile / Xenophobe' },
      ethic_fanatic_xenophobe: { axis: 'xeno', label: '亲外/排外轴', labelEn: 'Xenophile / Xenophobe' },
      ethic_absolute_xenophobe: { axis: 'xeno', label: '亲外/排外轴', labelEn: 'Xenophile / Xenophobe' },
      ethic_egalitarian: { axis: 'ega_auth', label: '平等/威权轴', labelEn: 'Egalitarian / Authoritarian' },
      ethic_fanatic_egalitarian: { axis: 'ega_auth', label: '平等/威权轴', labelEn: 'Egalitarian / Authoritarian' },
      ethic_absolute_egalitarian: { axis: 'ega_auth', label: '平等/威权轴', labelEn: 'Egalitarian / Authoritarian' },
      ethic_authoritarian: { axis: 'ega_auth', label: '平等/威权轴', labelEn: 'Egalitarian / Authoritarian' },
      ethic_fanatic_authoritarian: { axis: 'ega_auth', label: '平等/威权轴', labelEn: 'Egalitarian / Authoritarian' },
      ethic_absolute_authoritarian: { axis: 'ega_auth', label: '平等/威权轴', labelEn: 'Egalitarian / Authoritarian' },
      ethic_gestalt_consciousness: { axis: 'gestalt', label: '格式塔意识', labelEn: 'Gestalt Consciousness' }
    };

    function extractSingleEthicFromExpr(expr) {
      let cur = expr;
      for (let guard = 0; guard < 6; guard++) {
        if (Array.isArray(cur)) {
          if (cur.length !== 1) return null;
          cur = cur[0];
        } else if (cur && typeof cur === 'object') {
          const keys = Object.keys(cur);
          if (keys.length === 1 && keys[0].toUpperCase() === 'AND') {
            cur = cur[keys[0]];
          } else {
            return null;
          }
        } else {
          break;
        }
      }
      if (typeof cur !== 'string') return null;
      const s = cur.trim();
      const m = s.match(/^has_ethic\s*=\s*(ethic_[a-z0-9_]+)$/i);
      if (m) {
        const ethic = m[1].toLowerCase();
        return ETHIC_AXIS_MAP[ethic] ? ethic : null;
      }
      const bm = s.match(/^is_(militarist|pacifist|materialist|spiritualist|xenophile|xenophobe|egalitarian|authoritarian|gestalt)\s*=\s*yes$/i);
      if (bm) {
        const base = bm[1].toLowerCase();
        const mapped = base === 'gestalt' ? 'ethic_gestalt_consciousness' : `ethic_${base}`;
        return ETHIC_AXIS_MAP[mapped] ? mapped : null;
      }
      return null;
    }

    function areEthicsMutuallyExclusive(ethicA, ethicB) {
      if (!ethicA || !ethicB || ethicA === ethicB) return false;
      const a = ETHIC_AXIS_MAP[ethicA];
      const b = ETHIC_AXIS_MAP[ethicB];
      if (!a || !b) return false;
      if (a.axis === b.axis) return true;
      if (a.axis === 'gestalt' || b.axis === 'gestalt') return true;
      return false;
    }

    function toggleWeightModifier(modKey, checked) {
      const sep = modKey.lastIndexOf(':');
      if (sep <= 0) return;
      const nodeId = modKey.slice(0, sep);
      const modIdx = Number(modKey.slice(sep + 1));
      if (!checked) {
        state.activeModIdx.delete(modKey);
        return;
      }
      const node = NODE_MAP.get(nodeId);
      if (node && Array.isArray(node.wMods) && node.wMods[modIdx]) {
        const pickedEthic = extractSingleEthicFromExpr(node.wMods[modIdx].expr);
        if (pickedEthic) {
          node.wMods.forEach((m, j) => {
            if (j === modIdx) return;
            const otherEthic = extractSingleEthicFromExpr(m.expr);
            if (areEthicsMutuallyExclusive(pickedEthic, otherEthic)) {
              state.activeModIdx.delete(`${nodeId}:${j}`);
            }
          });
        }
      }
      state.activeModIdx.add(modKey);
    }

    function escHtml(str) {
      return String(str ?? '')
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;');
    }

    function filterDrawerEffects(n) {
      const rawEff = n.eff || [];
      const lowerNames = new Set();
      (n.blds || []).forEach(b => {
        if (b && b.name) lowerNames.add(String(b.name).trim().toLowerCase());
      });
      (n.unlocks || []).forEach(u => {
        if (u && u.name) lowerNames.add(String(u.name).trim().toLowerCase());
      });
      if (!lowerNames.size) return rawEff;
      const lowerArr = Array.from(lowerNames);
      const unlockRe = /^(?:解锁[^：:]{0,12}|允许清除障碍|Unlocks\s+[^:]{1,28}|Clear\s+Blocker)[：:]\s*(.+)$/i;
      const out = [];
      const seen = new Set();
      for (const ef of rawEff) {
        const s = String(ef || '').trim();
        if (!s || seen.has(s)) continue;
        const m = s.match(unlockRe);
        if (m) {
          const target = m[1].trim().toLowerCase();
          if (lowerNames.has(target)) continue;
          if (target.length >= 2 && lowerArr.some(nm => nm === target || nm.includes(target) || target.includes(nm))) {
            continue;
          }
        }
        seen.add(s);
        out.push(s);
      }
      return out;
    }

    function renderUnlockCard(nodeId, item, badgeLabel, badgeStyle, keyPrefix) {
      const stats = Array.isArray(item.stats) ? item.stats : [];
      const effs = Array.isArray(item.effects) ? item.effects : [];
      const desc = item.desc ? String(item.desc).trim() : '';
      const hasDetail = Boolean(stats.length || effs.length || desc);
      const ukey = `${nodeId}::${keyPrefix}::${item.id}`;
      const isOpen = hasDetail && state.expandedUnlocks.has(ukey);
      const subText = item.subLine || item.id;
      return `
        <div class="unlock-item${hasDetail ? ' has-detail' : ''}${isOpen ? ' is-open' : ''}" data-unlock-key="${escHtml(ukey)}">
          <div class="unlock-row"${hasDetail ? ` data-toggle-unlock="${escHtml(ukey)}" role="button" tabindex="0" aria-expanded="${isOpen ? 'true' : 'false'}"` : ''}>
            <div class="unlock-main">
              ${iconImgHtml(item.icon, 'unlock-icon')}
              <div style="min-width:0;flex:1;">
                <div class="unlock-name" title="${escHtml(item.name)}">${escHtml(item.name)}</div>
                <div class="unlock-sub">${escHtml(subText)}</div>
              </div>
            </div>
            <div class="unlock-right">
              <span class="node-tag" style="${badgeStyle}">${escHtml(badgeLabel)}</span>
              ${hasDetail ? '<span class="unlock-chevron" aria-hidden="true">▾</span>' : ''}
            </div>
          </div>
          ${hasDetail ? `
            <div class="unlock-detail-wrap">
              <div class="unlock-detail-inner">
                <div class="unlock-detail-body">
                  ${stats.length ? `<div class="unlock-stats">${stats.map(st => `<span class="unlock-stat-pill">${escHtml(st)}</span>`).join('')}</div>` : ''}
                  ${effs.length ? `<div class="unlock-effects">${effs.map(ef => `<div class="unlock-eff-line">✦ ${escHtml(ef)}</div>`).join('')}</div>` : ''}
                  ${desc ? `<div class="unlock-desc">${escHtml(desc)}</div>` : ''}
                </div>
              </div>
            </div>
          ` : ''}
        </div>
      `;
    }

    function renderDrawer() {
      const n = NODE_MAP.get(state.selectedId || state.lastAnchorId);
      if (!n) return;
      if (!getLoadedLangDetailPack(state.lang)) {
        ensureLangDetailsLoaded(state.lang);
      }
      const am = AREA_META[n.area] || AREA_META.engineering;
      const outEdges = OUT_EDGES.get(n.id) || [];
      const wModEthics = (n.wMods || []).map(m => extractSingleEthicFromExpr(m.expr));
      const drawerEff = filterDrawerEffects(n);

      let mult = 1.0;
      (n.wMods || []).forEach((m, idx) => { if (state.activeModIdx.has(`${n.id}:${idx}`)) mult *= m.factor; });
      const effWeight = Math.round(n.weight * mult * 100) / 100;

      $('detailDrawer').innerHTML = `
        <div class="drawer-header">
          <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:8px;">
            <div class="drawer-title-wrap">
              ${iconImgHtml(n.icon, 'drawer-icon')}
              <div style="min-width:0;">
                <div class="drawer-title">${n.rare ? '★ ' : ''}${n.dangerous ? '☠ ' : ''}${escapeHtml(n.name)}</div>
                <div class="drawer-en">${escapeHtml(n.id)} · ${escapeHtml(n.src)}</div>
              </div>
            </div>
            <span class="node-tag" style="background:${am.bg};color:${am.color};border:1px solid ${am.color}55;">${am.label} · T${n.tier}</span>
          </div>
          <div class="drawer-badges">
            ${n.cat ? `<span class="node-tag" style="background:rgba(255,255,255,0.06);color:var(--text-secondary);">${escapeHtml(n.cat)}</span>` : ''}
            ${renderModeBadges(n, false)}
            ${n.rare ? `<span class="node-tag" style="background:rgba(168,85,247,0.18);color:#e9d5ff;">${t('tagRareFull')}</span>` : ''}
            ${n.dangerous ? `<span class="node-tag" style="background:rgba(244,63,94,0.2);color:#fda4af;">${t('tagDangerousFull')}</span>` : ''}
            ${n.reqApCnt ? `<span class="node-tag" style="background:rgba(250,204,21,0.16);color:#fef08a;">${t('tagReqAp', { n: n.reqApCnt })}</span>` : ''}
          </div>
        </div>

        <div class="drawer-body">
          <div class="action-row">
            <button class="btn-primary" id="btnFocusFromDrawer" type="button">${state.focusOnly ? t('drawerFocusOn') : t('drawerFocusOff')}</button>
          </div>
          ${(!state.focusOnly && n.area !== state.area) ? `
            <div class="action-row">
              <button class="btn-switch-area" data-switch-area="${n.area}" data-switch-node="${n.id}" type="button">${t('drawerSwitchArea', { label: am.label, kind: n.area === 'ascension' ? t('drawerSwitchView') : t('drawerSwitchDisc') })}</button>
            </div>
          ` : ''}

          <div class="effect-card">
            <div class="section-title" style="color:#6ee7b7;"><span>${t('secEffects')}</span><span>${t('countItems', { n: drawerEff.length })}</span></div>
            ${n.desc ? `<p style="font-size:11.5px;color:var(--text-secondary);margin-bottom:${drawerEff.length ? '8px' : '0'};">${escHtml(n.desc)}</p>` : ''}
            ${drawerEff.length ? `<div style="display:flex;flex-wrap:wrap;gap:6px;">${drawerEff.map(ef => `<span class="effect-pill">✦ ${escHtml(ef)}</span>`).join('')}</div>` : ''}
            ${!drawerEff.length && !(n.blds && n.blds.length) && !(n.unlocks && n.unlocks.length) ? `<div style="margin-top:4px;"><span style="font-size:11.5px;color:var(--text-secondary);">${t('secEffectsFallback')}</span></div>` : ''}
          </div>

          ${((n.blds && n.blds.length) || (n.unlocks && n.unlocks.length)) ? `
            <div class="section-card">
              <div class="section-title"><span>${t('secUnlocks')}</span><span>${t('countItems', { n: (n.blds || []).length + (n.unlocks || []).length })}</span></div>
              <div class="unlock-list">
                ${(n.blds || []).map(b => renderUnlockCard(
                  n.id,
                  { ...b, subLine: `${b.id}${b.upkeep && b.upkeep.length ? ` · ${t('upkeepLabel')}: ${b.upkeep.join(' / ')}` : ''}` },
                  t('typeBuilding'),
                  'background:rgba(45,212,191,0.16);color:#99f6e4;',
                  'bld'
                )).join('')}
                ${(n.unlocks || []).map(u => renderUnlockCard(
                  n.id,
                  u,
                  u.type || t('typeUnlock'),
                  'background:rgba(56,189,248,0.14);color:#7dd3fc;',
                  u.kind || 'item'
                )).join('')}
              </div>
            </div>
          ` : ''}

          <div class="section-card">
            <div class="kpi-grid">
              <div class="kpi-box"><div class="kpi-label">${t('kpiCost')}</div><div class="kpi-val">${n.cost.toLocaleString()}</div></div>
              <div class="kpi-box"><div class="kpi-label">${t('kpiBaseWeight')}</div><div class="kpi-val">${n.weight}</div></div>
              <div class="kpi-box"><div class="kpi-label">${t('kpiSimWeight')}</div><div class="kpi-val" style="color:#6ee7b7;">${effWeight}</div></div>
            </div>
          </div>

          <!-- Multi-Prereqs (clean full-card click to smooth jump, zero checkboxes) -->
          <div class="section-card">
            <div class="section-title"><span>${t('secPrereq')}</span><span>${n.pAnd.length} AND / ${n.pOr.length} OR</span></div>
            ${n.pAnd.length ? `<div class="link-list" style="margin-bottom:8px;">${n.pAnd.map(pid => {
              const p = NODE_MAP.get(pid);
              const pName = p ? p.name : pid;
              const pArea = p && AREA_META[p.area] ? AREA_META[p.area].label : '';
              return `
                <div class="link-row" data-jump="${pid}" title="${escapeHtml(t('locateTitle', { name: pName }))}">
                  <div class="link-main">
                    ${p ? iconImgHtml(p.icon, 'link-icon') : ''}
                    <div style="min-width:0;flex:1;">
                      <div class="link-title">${escapeHtml(pName)}</div>
                      <div class="link-note">${escapeHtml(pid)}${pArea ? ` · ${escapeHtml(pArea)}` : ''}</div>
                    </div>
                  </div>
                  <div style="display:flex;align-items:center;gap:5px;flex-shrink:0;">
                    <span class="node-tag" style="background:rgba(56,189,248,0.16);color:#7dd3fc;">AND</span>
                    <span class="link-jump-btn">${t('locate')} ↗</span>
                  </div>
                </div>
              `;
            }).join('')}</div>` : `<div style="font-size:11.5px;color:var(--text-muted);margin-bottom:6px;">${t('noAndPrereq')}</div>`}

            ${n.pOr.map((grp, i) => `
              <div class="or-box">
                <div style="display:flex;justify-content:space-between;font-size:11px;font-weight:700;color:#fef08a;">
                  <span>${t('orGroupTitle', { i: i + 1 })}</span>
                </div>
                ${grp.map(pid => {
                  const p = NODE_MAP.get(pid);
                  const pName = p ? p.name : pid;
                  const pArea = p && AREA_META[p.area] ? AREA_META[p.area].label : '';
                  return `
                    <div class="link-row" data-jump="${pid}" title="${escapeHtml(t('locateTitle', { name: pName }))}">
                      <div class="link-main">
                        ${p ? iconImgHtml(p.icon, 'link-icon') : ''}
                        <div style="min-width:0;flex:1;">
                          <div class="link-title">${escapeHtml(pName)}</div>
                          <div class="link-note">${escapeHtml(pid)}${pArea ? ` · ${escapeHtml(pArea)}` : ''}</div>
                        </div>
                      </div>
                      <div style="display:flex;align-items:center;gap:5px;flex-shrink:0;">
                        <span class="node-tag" style="background:rgba(250,204,21,0.16);color:#fef08a;">OR</span>
                        <span class="link-jump-btn">${t('locate')} ↗</span>
                      </div>
                    </div>
                  `;
                }).join('')}
              </div>
            `).join('')}
          </div>

          <div class="section-card">
            <div class="section-title"><span>${t('secEligibility')}</span><span>${t('zLockCount', { n: (n.zLocks || []).length })}</span></div>
            ${n.pot && n.pot.length ? `<div class="cond-box"><div class="cond-box-title" style="color:#7dd3fc;">${t('condSpawn')}</div>${renderCondHtml(n.pot)}</div>` : `<div style="font-size:11.5px;color:var(--text-muted);margin-bottom:6px;">${t('condNoLimit')}</div>`}
            ${n.pos && n.pos.length ? `<div class="cond-box"><div class="cond-box-title" style="color:#fef08a;">${t('condPossible')}</div>${renderCondHtml(n.pos)}</div>` : ''}
            ${n.zLocks && n.zLocks.length ? n.zLocks.map(z => `<div class="cond-box zlock"><div class="cond-box-title" style="color:#fda4af;">${t('condZeroLock')}</div>${renderCondHtml(z.expr)}</div>`).join('') : ''}
            ${(n.pot && n.pot.length) || (n.pos && n.pos.length) || (n.zLocks && n.zLocks.length) ? `
              <details style="margin-top:6px;">
                <summary style="cursor:pointer;font-size:11px;color:var(--text-muted);">${t('rawCondSummary')}</summary>
                <div class="ast-code" style="margin-top:5px;">${escapeHtml(JSON.stringify({ potential: n.pot, possible: n.pos, factor_zero: n.zLocks }, null, 2))}</div>
              </details>
            ` : ''}
          </div>

          ${(n.wMods && n.wMods.length) ? `
            <div class="section-card">
              <div class="section-title"><span>${t('secWeightMods')}</span><span style="font-family:var(--font-mono);color:#6ee7b7;">×${mult.toFixed(2)} → ${effWeight}</span></div>
              <div class="link-list">
                ${n.wMods.map((m, idx) => {
                  const key = `${n.id}:${idx}`;
                  const chk = state.activeModIdx.has(key) ? 'checked' : '';
                  const eth = wModEthics[idx];
                  const hasMutexPeer = Boolean(eth && wModEthics.some((oe, j) => j !== idx && areEthicsMutuallyExclusive(eth, oe)));
                  const axisLbl = eth ? (state.lang !== 'zh' ? ETHIC_AXIS_MAP[eth].labelEn : ETHIC_AXIS_MAP[eth].label) : '';
                  const mutexTag = hasMutexPeer
                    ? `<span class="mod-mutex-hint" title="${escapeHtml(t('mutexTitle'))}">${t('mutexPrefix')}${escapeHtml(axisLbl)}</span>`
                    : '';
                  return `<div class="mod-item"><label><input type="checkbox" data-mod-key="${key}"${eth ? ` data-ethic="${eth}"` : ''} ${chk} /><div class="mod-cond-wrap">${renderCondHtml(m.expr)}${mutexTag}</div></label><span style="font-family:var(--font-mono);font-weight:700;flex-shrink:0;color:${m.factor >= 1 ? '#10b981' : '#f43f5e'};">×${m.factor}</span></div>`;
                }).join('')}
              </div>
            </div>
          ` : ''}

          <div class="section-card">
            <div class="section-title"><span>${t('secDownstream', { n: outEdges.length })}</span><span style="color:#f97316;">${t('downstreamSub')}</span></div>
            <div class="link-list">
              ${outEdges.length ? outEdges.map(e => {
                const tn = NODE_MAP.get(e.target);
                const tam = AREA_META[tn ? tn.area : 'engineering'] || AREA_META.engineering;
                const tName = tn ? tn.name : e.target;
                return `
                  <div class="link-row" data-jump="${e.target}" title="${escapeHtml(t('locateTitle', { name: tName }))}">
                    <div class="link-main">
                      ${tn ? iconImgHtml(tn.icon, 'link-icon') : ''}
                      <div style="min-width:0;flex:1;">
                        <div class="link-title">${escapeHtml(tName)}</div>
                        <div class="link-note">${escapeHtml(formatEdgeNote(e))}</div>
                      </div>
                    </div>
                    <div style="display:flex;align-items:center;gap:5px;flex-shrink:0;">
                      <span class="node-tag" style="background:${tam.bg};color:${tam.color};">${tam.label}</span>
                      <span class="link-jump-btn">${t('locate')} ↗</span>
                    </div>
                  </div>
                `;
              }).join('') : `<div style="font-size:11.5px;color:var(--text-muted);">${t('noDownstream')}</div>`}
            </div>
          </div>
        </div>
      `;
    }

    function cancelPanAnim() {
      if (state.panAnimRaf !== null && typeof cancelAnimationFrame === 'function') {
        cancelAnimationFrame(state.panAnimRaf);
      }
      state.panAnimRaf = null;
    }

    function renderCatLaneOverlay() {
      const overlay = $('catLaneOverlay');
      if (!overlay) return;
      const lanes = state.catLanes || [];
      if (!lanes.length || state.focusOnly || state.area === 'ascension') {
        if (overlay.innerHTML) overlay.innerHTML = '';
        return;
      }
      const vp = $('canvasViewport');
      const vh = (vp && vp.clientHeight) ? vp.clientHeight : 600;
      const { x, y, scale } = state.transform;
      const pills = [];
      let lastBottom = -999;
      for (const lane of lanes) {
        const syTop = y + lane.top * scale;
        const syBot = y + (lane.top + lane.height) * scale;
        if (syBot < 32 || syTop > vh - 46) continue;
        // Show floating screen-space badge when left gutter header is panned off-screen OR zoomed out small
        const headerRightScreenX = x + ((lane.left || 40) + 145) * scale;
        if (headerRightScreenX > 36 && scale >= 0.68 && syTop >= 6) continue;
        let py = Math.max(12, Math.round(syTop + 10));
        py = Math.min(py, Math.max(12, Math.round(syBot - 38)));
        py = Math.min(py, vh - 58);
        if (py < lastBottom + 6) py = lastBottom + 6;
        if (py > vh - 54) continue;
        lastBottom = py + 30;
        pills.push(
          `<div class="cat-lane-sticky-pill" style="top:${py}px;border-left-color:${lane.color};border-color:${hexToRgba(lane.color, 0.42)};color:${lane.color};">` +
          `<span class="cat-lane-dot" style="background:${lane.color};box-shadow:0 0 8px ${hexToRgba(lane.color, 0.6)};"></span>` +
          `<span>${escapeHtml(lane.name)}</span>` +
          `<span class="pill-cnt">· ${lane.count}</span>` +
          `</div>`
        );
      }
      overlay.innerHTML = pills.join('');
    }

    function applyTransform() {
      const { x, y, scale } = state.transform;
      $('canvasWorld').style.transform = `translate(${x}px, ${y}px) scale(${scale})`;
      $('zoomPct').textContent = Math.round(scale * 100) + '%';
      renderCatLaneOverlay();
    }

    function computeCenterTransform(id, minScale = 0.72) {
      const pos = state.nodePositions[id];
      if (!pos) return null;
      const vp = $('canvasViewport');
      const vw = vp.clientWidth || 900, vh = vp.clientHeight || 600;
      const scale = Math.max(state.transform.scale, minScale);
      const cy = pos.cy !== undefined ? pos.cy : (pos.topY + 44);
      return { scale, x: Math.round(vw / 2 - pos.cx * scale), y: Math.round(vh / 2 - cy * scale) };
    }

    function smoothPanToTransform(target, duration = 360, onDone = null) {
      if (!target) return;
      cancelPanAnim();
      const start = { ...state.transform };
      if (duration <= 0 || typeof requestAnimationFrame !== 'function') {
        state.transform = { ...target };
        applyTransform();
        renderEdgeJumpPills();
        if (onDone) onDone();
        return;
      }
      const t0 = (typeof performance !== 'undefined' && performance.now) ? performance.now() : Date.now();
      function step(now) {
        const cur = (typeof now === 'number') ? now : Date.now();
        const raw = Math.min(1, Math.max(0, (cur - t0) / duration));
        const ease = 1 - Math.pow(1 - raw, 3);
        state.transform = {
          x: Math.round(start.x + (target.x - start.x) * ease),
          y: Math.round(start.y + (target.y - start.y) * ease),
          scale: start.scale + (target.scale - start.scale) * ease
        };
        applyTransform();
        if (raw < 1) {
          state.panAnimRaf = requestAnimationFrame(step);
        } else {
          state.panAnimRaf = null;
          state.transform = { ...target };
          applyTransform();
          renderEdgeJumpPills();
          if (onDone) onDone();
        }
      }
      state.panAnimRaf = requestAnimationFrame(step);
    }

    function flashNodeCard(id) {
      const { nodesEl } = getLayerParts(getActiveLayerKey());
      const el = nodesEl ? nodesEl.querySelector(`.dag-node[data-node-id="${id}"]`) : null;
      if (!el) return;
      el.classList.add('jump-flash');
      setTimeout(() => el.classList.remove('jump-flash'), 900);
    }

    function smoothJumpAlongEdge(fromId, toId) {
      const fromNode = NODE_MAP.get(fromId);
      const targetTf = computeCenterTransform(toId, 0.72);
      if (!targetTf) return;
      state.navStack.push({
        area: state.area,
        nodeId: fromId,
        nodeName: fromNode ? fromNode.name : fromId,
        transform: { ...state.transform }
      });
      renderReturnBar();
      smoothPanToTransform(targetTf, 360, () => flashNodeCard(toId));
    }

    function crossAreaJump(fromId, targetArea, targetNodeId) {
      const fromNode = NODE_MAP.get(fromId);
      state.navStack.push({
        area: state.area,
        nodeId: fromId || state.selectedId,
        nodeName: fromNode ? fromNode.name : (fromId || state.selectedId || ''),
        transform: { ...state.transform }
      });
      state.area = targetArea;
      state.catFilter = 'all';
      state.focusOnly = false;
      state.selectedId = targetNodeId;
      renderAll('smooth-center');
    }

    function popNavReturn() {
      if (!state.navStack.length) return;
      const entry = state.navStack.pop();
      if (entry.area && entry.area !== state.area) {
        state.area = entry.area;
        state.catFilter = 'all';
        state.focusOnly = false;
        state.selectedId = entry.nodeId;
        renderAll('none');
      } else {
        renderReturnBar();
      }
      const targetTf = entry.transform || computeCenterTransform(entry.nodeId, 0.72);
      smoothPanToTransform(targetTf, 360, () => flashNodeCard(entry.nodeId));
    }

    function fitToScreen() {
      cancelPanAnim();
      const vp = $('canvasViewport');
      const vw = vp.clientWidth || 900, vh = vp.clientHeight || 600;
      const { width, height } = state.worldBounds;
      const scale = Math.min(0.95, Math.max(0.14, Math.min((vw - 36) / width, (vh - 36) / height)));
      state.transform = {
        scale,
        x: Math.max(14, Math.round((vw - width * scale) / 2)),
        y: Math.max(14, Math.round((vh - height * scale) / 2))
      };
      applyTransform();
      renderEdgeJumpPills();
    }

    function centerOnNode(id, smooth = false) {
      cancelPanAnim();
      const tf = computeCenterTransform(id, 0.72);
      if (!tf) { fitToScreen(); return; }
      if (smooth) {
        smoothPanToTransform(tf, 320, () => flashNodeCard(id));
        return;
      }
      state.transform = tf;
      applyTransform();
      renderEdgeJumpPills();
    }

    function focusNode(id) {
      return centerOnNode(id, false);
    }

    function renderAll(fitMode = 'none') {
      renderBars();
      renderDAG(fitMode);
      renderDrawer();
      renderReturnBar();
    }

    function jumpToNode(id, center = true, allowAreaSwitch = true) {
      const n = NODE_MAP.get(id);
      if (!n) return;
      state.selectedId = id;
      let modeChanged = false;
      if (!state.focusOnly) {
        if (n.area !== state.area) {
          if (allowAreaSwitch) {
            state.area = n.area;
            state.catFilter = 'all';
            state.navStack = [];
          }
        } else if (state.catFilter !== 'all' && (n.catId || 'other') !== state.catFilter) {
          state.catFilter = 'all';
        }
        if (n.area === state.area) {
          if (state.empireMode === 'settled' && n.nomad === 'nomadic') { state.empireMode = 'all'; modeChanged = true; }
          if (state.empireMode === 'nomadic' && n.nomad === 'settled') { state.empireMode = 'all'; modeChanged = true; }
          if (state.shipMode === 'mech' && n.ship === 'bio') { state.shipMode = 'all'; modeChanged = true; }
          if (state.shipMode === 'bio' && n.ship === 'mech') { state.shipMode = 'all'; modeChanged = true; }
        }
      }
      if (modeChanged) invalidateAreaLayers();
      renderAll(center ? 'smooth-center' : 'none');
    }

    function initEvents() {
      $('viewTabs').addEventListener('click', e => {
        const btn = e.target.closest('[data-area]');
        if (!btn) return;
        const nextArea = btn.dataset.area;
        if (nextArea === state.area && !state.focusOnly && state.catFilter === 'all') return;
        state.area = nextArea;
        state.catFilter = 'all';
        state.focusOnly = false;
        state.navStack = [];
        scheduleViewRender('fit');
      });

      $('btnToggleFocusOnly').addEventListener('click', () => {
        state.focusOnly = !state.focusOnly;
        state.navStack = [];
        scheduleViewRender('fit');
      });

      $('btnClearSel').addEventListener('click', () => {
        state.selectedId = null;
        state.hoveredId = null;
        state.focusOnly = false;
        state.navStack = [];
        renderAll('fit');
      });

      const langSel = $('langSelect');
      if (langSel) {
        langSel.addEventListener('change', () => {
          applyLanguage(langSel.value, { persist: true, syncUrl: true, rerender: true });
        });
      }

      $('edgeJumpLayer').addEventListener('click', e => {
        const crossPill = e.target.closest('[data-cross-jump-area]');
        if (crossPill) {
          e.stopPropagation();
          crossAreaJump(crossPill.dataset.crossJumpFrom, crossPill.dataset.crossJumpArea, crossPill.dataset.crossJumpId);
          return;
        }
        const pill = e.target.closest('.edge-jump-pill');
        if (!pill) return;
        e.stopPropagation();
        smoothJumpAlongEdge(pill.dataset.jumpFrom, pill.dataset.jumpTo);
      });

      $('floatingReturnBar').addEventListener('click', e => {
        e.stopPropagation();
        if (e.target.closest('#btnNavReturn')) {
          popNavReturn();
          return;
        }
        if (e.target.closest('#btnNavReturnClear')) {
          state.navStack = [];
          renderReturnBar();
        }
      });

      document.querySelector('.sub-toolbar').addEventListener('click', e => {
        const em = e.target.closest('[data-emp-mode]');
        if (em) {
          state.empireMode = em.dataset.empMode;
          saveSharedState({ empireMode: state.empireMode });
          invalidateAreaLayers();
          if (state.selectedId && !matchesMode(NODE_MAP.get(state.selectedId))) {
            state.selectedId = null;
            state.navStack = [];
          }
          if (state.lastAnchorId && !matchesMode(NODE_MAP.get(state.lastAnchorId))) {
            state.lastAnchorId = null;
          }
          state.focusOnly = false;
          scheduleViewRender('fit');
          scheduleIdlePrerender(300);
          return;
        }
        const sm = e.target.closest('[data-ship-mode]');
        if (sm) {
          state.shipMode = sm.dataset.shipMode;
          saveSharedState({ shipMode: state.shipMode });
          invalidateAreaLayers();
          if (state.selectedId && !matchesMode(NODE_MAP.get(state.selectedId))) {
            state.selectedId = null;
            state.navStack = [];
          }
          if (state.lastAnchorId && !matchesMode(NODE_MAP.get(state.lastAnchorId))) {
            state.lastAnchorId = null;
          }
          state.focusOnly = false;
          scheduleViewRender('fit');
          scheduleIdlePrerender(300);
          return;
        }
        const c = e.target.closest('[data-cat]');
        if (c) { state.catFilter = c.dataset.cat; state.focusOnly = false; scheduleViewRender('fit'); return; }
        const j = e.target.closest('[data-jump]');
        if (j) { jumpToNode(j.dataset.jump, true); }
      });

      $('areaLayersHost').addEventListener('click', e => {
        const card = e.target.closest('[data-node-id]');
        if (!card) return;
        e.stopPropagation();
        const cid = card.dataset.nodeId;
        if (state.selectedId === cid) {
          state.selectedId = null;
          state.focusOnly = false;
        } else {
          state.selectedId = cid;
        }
        // Selecting a node never needs to rebuild the Keep-Alive layer!
        applyHighlightState();
        renderDrawer();
        renderReturnBar();
      });

      $('areaLayersHost').addEventListener('mouseover', e => {
        const card = e.target.closest('[data-node-id]');
        const nextHover = card ? card.dataset.nodeId : null;
        if (nextHover !== state.hoveredId) {
          state.hoveredId = nextHover;
          applyHighlightState();
        }
      });

      $('areaLayersHost').addEventListener('mouseleave', () => {
        if (state.hoveredId !== null) {
          state.hoveredId = null;
          applyHighlightState();
        }
      });

      let downPos = null;
      $('canvasViewport').addEventListener('mousedown', e => { downPos = { x: e.clientX, y: e.clientY }; });
      $('canvasViewport').addEventListener('click', e => {
        if (e.target.closest('.dag-node') || e.target.closest('.edge-jump-pill') || e.target.closest('.floating-return-bar') || e.target.closest('.floating-zoom') || e.target.closest('.floating-legend')) return;
        if (downPos && Math.hypot(e.clientX - downPos.x, e.clientY - downPos.y) > 5) return;
        if (state.selectedId) {
          state.selectedId = null;
          state.focusOnly = false;
          state.navStack = [];
          applyHighlightState();
          renderDrawer();
          renderReturnBar();
        }
      });

      $('detailDrawer').addEventListener('click', e => {
        const tu = e.target.closest('[data-toggle-unlock]');
        if (tu) {
          const ukey = tu.dataset.toggleUnlock;
          const card = tu.closest('.unlock-item');
          if (state.expandedUnlocks.has(ukey)) {
            state.expandedUnlocks.delete(ukey);
            if (card) card.classList.remove('is-open');
            tu.setAttribute('aria-expanded', 'false');
          } else {
            state.expandedUnlocks.add(ukey);
            if (card) card.classList.add('is-open');
            tu.setAttribute('aria-expanded', 'true');
          }
          return;
        }
        const sw = e.target.closest('[data-switch-area]');
        if (sw) {
          const targetArea = sw.dataset.switchArea;
          const targetId = sw.dataset.switchNode || state.selectedId;
          crossAreaJump(state.selectedId, targetArea, targetId);
          return;
        }
        const j = e.target.closest('[data-jump]');
        if (j) { jumpToNode(j.dataset.jump, true, false); return; }
        if (e.target.closest('#btnFocusFromDrawer')) {
          state.focusOnly = !state.focusOnly;
          renderAll('fit');
        }
      });

      $('detailDrawer').addEventListener('change', e => {
        const cb = e.target.closest('input[data-mod-key]');
        if (!cb) return;
        toggleWeightModifier(cb.dataset.modKey, cb.checked);
        renderDrawer();
      });

      // Global bilingual search (current language + other language + internal ID)
      const inp = $('searchInput'), dd = $('searchDropdown');
      function nodeMatchesQuery(n, q) {
        if (n.name.toLowerCase().includes(q) || n.id.toLowerCase().includes(q)) return true;
        if ((n.cat || '').toLowerCase().includes(q)) return true;
        if ((n.eff || []).some(ef => ef.toLowerCase().includes(q))) return true;
        if ((n.blds || []).some(b => (b.name || '').toLowerCase().includes(q) || (b.id || '').toLowerCase().includes(q))) return true;
        if ((n.unlocks || []).some(u => (u.name || '').toLowerCase().includes(q) || (u.id || '').toLowerCase().includes(q))) return true;
        const alt = null;
        if (alt) {
          if ((alt.name || '').toLowerCase().includes(q)) return true;
          if ((alt.cat || '').toLowerCase().includes(q)) return true;
          if (Array.isArray(alt.eff) && alt.eff.some(ef => String(ef).toLowerCase().includes(q))) return true;
          if (Array.isArray(alt.blds) && alt.blds.some(b => (b.name || '').toLowerCase().includes(q))) return true;
          if (alt.blds && !Array.isArray(alt.blds) && Object.values(alt.blds).some(b => (b.name || '').toLowerCase().includes(q))) return true;
          if (Array.isArray(alt.unlocks) && alt.unlocks.some(u => (u.name || '').toLowerCase().includes(q))) return true;
          if (alt.unlocks && !Array.isArray(alt.unlocks) && Object.values(alt.unlocks).some(u => (u.name || '').toLowerCase().includes(q))) return true;
        }
        return false;
      }
      inp.addEventListener('input', () => {
        const q = inp.value.trim().toLowerCase();
        if (!q) { dd.classList.remove('open'); return; }
        const hits = DB.nodes.filter(n => matchesMode(n) && nodeMatchesQuery(n, q)).slice(0, 18);
        dd.innerHTML = hits.length ? hits.map(h => {
          const am = AREA_META[h.area] || AREA_META.engineering;
          const alt = null;
          const altName = (alt && alt.name && alt.name !== h.name) ? ` · ${escapeHtml(alt.name)}` : '';
          return `<div class="search-item" data-search-id="${h.id}"><div><div style="font-weight:600;font-size:12px;">${escapeHtml(h.name)}</div><div style="font-size:10.5px;color:var(--text-muted);font-family:var(--font-mono);">${escapeHtml(h.id)}${altName}</div></div><span style="display:inline-flex;align-items:center;gap:4px;flex-shrink:0;">${renderModeBadges(h, true)}<span class="node-tag" style="background:${am.bg};color:${am.color};">${am.label} T${h.tier}</span></span></div>`;
        }).join('') : `<div style="padding:12px;color:var(--text-muted);text-align:center;">${t('searchNoMatch')}</div>`;
        dd.classList.add('open');
      });
      dd.addEventListener('click', e => {
        const item = e.target.closest('[data-search-id]');
        if (!item) return;
        dd.classList.remove('open'); inp.value = '';
        jumpToNode(item.dataset.searchId, true);
      });
      document.addEventListener('click', e => { if (!e.target.closest('.search-wrap')) dd.classList.remove('open'); });

      // Pan & Zoom
      const vp = $('canvasViewport');
      vp.addEventListener('mousedown', e => {
        if (e.target.closest('.dag-node') || e.target.closest('.edge-jump-pill') || e.target.closest('.floating-return-bar') || e.target.closest('.floating-zoom')) return;
        cancelPanAnim();
        state.isPanning = true;
        state.panStart = { x: e.clientX - state.transform.x, y: e.clientY - state.transform.y };
      });
      window.addEventListener('mousemove', e => {
        if (!state.isPanning) return;
        state.transform.x = e.clientX - state.panStart.x;
        state.transform.y = e.clientY - state.panStart.y;
        applyTransform();
      });
      window.addEventListener('mouseup', () => {
        if (state.isPanning) {
          state.isPanning = false;
          renderEdgeJumpPills();
        }
      });
      vp.addEventListener('wheel', e => {
        e.preventDefault();
        cancelPanAnim();
        const rect = vp.getBoundingClientRect();
        const mx = e.clientX - rect.left, my = e.clientY - rect.top;
        const factor = e.deltaY < 0 ? 1.12 : 0.89;
        const nextScale = Math.min(1.6, Math.max(0.12, state.transform.scale * factor));
        const ratio = nextScale / state.transform.scale;
        state.transform.x = mx - (mx - state.transform.x) * ratio;
        state.transform.y = my - (my - state.transform.y) * ratio;
        state.transform.scale = nextScale;
        applyTransform();
        renderEdgeJumpPills();
      }, { passive: false });

      $('btnZoomIn').addEventListener('click', () => { cancelPanAnim(); state.transform.scale = Math.min(1.6, state.transform.scale * 1.18); applyTransform(); renderEdgeJumpPills(); });
      $('btnZoomOut').addEventListener('click', () => { cancelPanAnim(); state.transform.scale = Math.max(0.12, state.transform.scale * 0.85); applyTransform(); renderEdgeJumpPills(); });
      $('btnFitScreen').addEventListener('click', fitToScreen);
      $('btnCenterSel').addEventListener('click', () => centerOnNode(state.selectedId));
      window.addEventListener('resize', fitToScreen);

      $('btnOpenJson').addEventListener('click', () => {
        const n = NODE_MAP.get(state.selectedId) || DB.nodes[0];
        $('jsonModalTitle').textContent = `${t('jsonTitlePrefix')}${n.name} (${n.id})`;
        $('jsonModalBody').textContent = JSON.stringify(n, null, 2);
        $('jsonModal').classList.add('open');
      });
      $('btnCloseJson').addEventListener('click', () => $('jsonModal').classList.remove('open'));
      $('jsonModal').addEventListener('click', e => { if (e.target === $('jsonModal')) $('jsonModal').classList.remove('open'); });
    }

    function checkHashFocus() {
      const h = window.location.hash || '';
      const m = h.match(/#focus=([^&]+)/);
      if (!m) return false;
      const tid = decodeURIComponent(m[1]);
      const target = NODE_MAP.get(tid);
      if (!target) return false;
      if (state.empireMode === 'settled' && (target.nomad === 'nomadic' || target.nomad === 'nomad_only')) state.empireMode = 'all';
      if (state.empireMode === 'nomadic' && (target.nomad === 'settled' || target.nomad === 'settled_only')) state.empireMode = 'all';
      if (state.shipMode === 'mech' && target.ship === 'bio') state.shipMode = 'all';
      if (state.shipMode === 'bio' && target.ship === 'mech') state.shipMode = 'all';
      state.area = target.area || 'engineering';
      state.catFilter = 'all';
      state.focusOnly = false;
      state.selectedId = tid;
      renderAll('center');
      return true;
    }
    function nextFrame() {
      return new Promise(resolve => {
        if (typeof requestAnimationFrame === 'function') {
          requestAnimationFrame(() => setTimeout(resolve, 0));
        } else {
          setTimeout(resolve, 0);
        }
      });
    }

    function setBootProgress(pct, stageText) {
      const clamped = Math.max(0, Math.min(100, Math.round(pct)));
      const fill = $('bootBarFill');
      const pctEl = $('bootPct');
      const stageEl = $('bootStage');
      if (fill) fill.style.width = clamped + '%';
      if (pctEl) pctEl.textContent = clamped + '%';
      if (stageEl && stageText) stageEl.textContent = stageText;
    }

    function hideBootLoader() {
      const loader = $('bootLoader');
      if (!loader) return;
      loader.classList.add('fade-out');
      setTimeout(() => loader.classList.add('hidden'), 300);
    }

    let _switchRenderSeq = 0;
    let _switchHideTimer = null;
    function setSwitchProgress(pct, show = true) {
      const bar = $('switchProgressBar');
      const fill = $('switchProgressFill');
      if (!bar || !fill) return;
      if (_switchHideTimer) { clearTimeout(_switchHideTimer); _switchHideTimer = null; }
      if (show) bar.classList.add('active');
      fill.style.width = Math.max(0, Math.min(100, pct)) + '%';
      if (pct >= 100) {
        _switchHideTimer = setTimeout(() => {
          bar.classList.remove('active');
          setTimeout(() => { fill.style.width = '0%'; }, 220);
        }, 160);
      }
    }

    function scheduleViewRender(fitMode = 'fit') {
      const seq = ++_switchRenderSeq;
      const layerKey = getActiveLayerKey();
      const rec = AREA_LAYER_STATE[layerKey];
      // If Keep-Alive layer is already warm & clean, switch synchronously (<5ms, zero frame delay!)
      if (rec && !rec.dirty && rec.layout && layerKey !== 'dynamic') {
        renderBars();
        renderDAG(fitMode);
        renderDrawer();
        renderReturnBar();
        return;
      }
      renderBars();
      setSwitchProgress(35, true);
      const run = () => {
        if (seq !== _switchRenderSeq) return;
        renderDAG(fitMode);
        renderDrawer();
        renderReturnBar();
        setSwitchProgress(100, true);
      };
      if (typeof requestAnimationFrame === 'function') {
        requestAnimationFrame(() => {
          if (seq !== _switchRenderSeq) return;
          setSwitchProgress(72, true);
          requestAnimationFrame(run);
        });
      } else {
        setTimeout(run, 0);
      }
    }

    async function bootApp() {
      try {
        state.lang = detectInitialLang();
        populateLangSelect();
        setBootProgress(15, t('bootLoad'));
        await loadLangPack(state.lang).catch(() => loadLangPack('en').catch(() => null));
        applyNodeLanguage(state.lang);
        applyStaticI18n();
        initEvents();
        await nextFrame();

        setBootProgress(40, t('bootIndex'));
        const iconProbePromise = probeIconsAvailable();
        rebuildIndexes();
        applyStaticI18n();
        const defaultId = NODE_MAP.has('tech_mega_engineering')
          ? 'tech_mega_engineering'
          : (DB.nodes && DB.nodes[0] ? DB.nodes[0].id : null);
        state.selectedId = defaultId;
        state.lastAnchorId = defaultId;

        let initialFit = 'fit';
        const hashId = (location.hash || '').replace(/^#/, '');
        if (hashId && NODE_MAP.has(hashId)) {
          const hn = NODE_MAP.get(hashId);
          state.area = hn.area;
          state.catFilter = 'all';
          state.focusOnly = false;
          state.selectedId = hashId;
          state.lastAnchorId = hashId;
          initialFit = 'center';
        }
        renderBars();
        await nextFrame();

        setBootProgress(62, t('bootLayout'));
        const layerKey = getActiveLayerKey();
        const layout = prepareDAGLayout({ area: state.area, catFilter: state.catFilter, focusOnly: state.focusOnly, applyToState: true });
        const parts = getLayerParts(layerKey);
        if (parts.zonesEl) parts.zonesEl.innerHTML = layout.zonesHtml;
        if (parts.tiersEl) parts.tiersEl.innerHTML = layout.tiersHtml;
        showOnlyLayer(layerKey);
        await iconProbePromise;
        await nextFrame();

        await mountDAGNodesChunked(layout, frac => {
          setBootProgress(62 + Math.round(frac * 24), t('bootLayout'));
        }, parts.nodesEl);
        await nextFrame();

        setBootProgress(92, t('bootEdges'));
        renderDAGEdges(layout, parts.svg);
        const rec = AREA_LAYER_STATE[layerKey];
        if (rec) {
          rec.cacheKey = layout.cacheKey;
          rec.dirty = false;
          rec.layout = layout;
          rec.buildCount++;
          PERF_STATS.layerBuilds++;
        }
        finishDAGRender(initialFit);
        renderDrawer();
        renderReturnBar();
        await nextFrame();

        setBootProgress(100, t('bootDone'));
        await new Promise(r => setTimeout(r, 90));
        // Background-load rich drawer details & condition dictionary right after first paint
        if (typeof requestIdleCallback === 'function') {
          requestIdleCallback(() => ensureLangDetailsLoaded(state.lang), { timeout: 400 });
        } else {
          setTimeout(() => ensureLangDetailsLoaded(state.lang), 60);
        }
        scheduleIdlePrerender(300);
      } catch (err) {
        console.error('[Stellaris TechTree] boot error:', err);
        setBootProgress(100, t('bootFallbackDone'));
      } finally {
        hideBootLoader();
      }
    }

    window.addEventListener('hashchange', checkHashFocus);
    if (document.readyState === 'loading') {
      document.addEventListener('DOMContentLoaded', () => { bootApp(); });
    } else {
      bootApp();
    }
  </script>
<div id="footerDisclaimer" style="position:fixed;left:14px;bottom:10px;z-index:20;font-size:11px;color:rgba(148,163,184,0.68);background:rgba(10,15,28,0.72);padding:3px 8px;border-radius:6px;border:1px solid rgba(148,163,184,0.16);pointer-events:none;">非官方粉丝工具 · Stellaris 数据与图标版权归 Paradox Interactive AB 所有</div>
<!-- Cloudflare Web Analytics --><script type='module' src='https://static.cloudflareinsights.com/beacon.min.js' data-cf-beacon='{"token": "8b89c25ace4e4b528c82733f1c25bccc"}'></script><!-- End Cloudflare Web Analytics -->
</body>
</html>
'''



PORTAL_HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <meta name="google-site-verification" content="clIc6aBYqjXnvLq2-kN1_1jUdBIP3DSnIRxmjREwE5M" />
  <title>Stellaris（群星）科技树与飞升图谱</title>
  <style>
    :root {
      --bg: #090d16; --surface: #0f1624; --card: #131c2e; --border: rgba(148,163,184,0.18);
      --text: #f1f5f9; --muted: #94a3b8; --cyan: #38bdf8; --green: #10b981;
    }
    * { box-sizing: border-box; margin: 0; padding: 0; }
    body {
      min-height: 100vh; background: radial-gradient(circle at top, #132038 0%, var(--bg) 60%);
      color: var(--text); font-family: "Inter", "PingFang SC", "Microsoft YaHei", sans-serif;
      display: flex; flex-direction: column; align-items: center; justify-content: center; padding: 32px 20px;
    }
    .wrap { width: min(560px, 100%); }
    .hero { text-align: center; margin-bottom: 32px; }
    .badge {
      display: inline-block; padding: 4px 12px; border-radius: 99px; font-size: 12px; font-weight: 600;
      background: rgba(56,189,248,0.14); color: #7dd3fc; border: 1px solid rgba(56,189,248,0.35); margin-bottom: 14px;
    }
    h1 { font-size: clamp(24px, 4vw, 34px); font-weight: 800; letter-spacing: -0.02em; margin-bottom: 10px; }
    .sub { color: var(--muted); font-size: 14px; max-width: 520px; margin: 0 auto; line-height: 1.6; }
    .card {
      background: rgba(19, 28, 46, 0.90); border: 1px solid var(--border); border-radius: 16px;
      padding: 26px; color: inherit; transition: all 0.2s ease;
      display: flex; flex-direction: column; justify-content: space-between; gap: 20px;
      box-shadow: 0 12px 32px rgba(0,0,0,0.35);
    }
    .card:hover { transform: translateY(-3px); border-color: rgba(56,189,248,0.55); box-shadow: 0 18px 40px rgba(56,189,248,0.14); }
    .card-top { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
    .icon { width: 44px; height: 44px; border-radius: 12px; display: flex; align-items: center; justify-content: center; font-size: 22px; flex-shrink: 0; }
    .tag { font-size: 11px; font-weight: 700; padding: 3px 9px; border-radius: 99px; }
    .title { font-size: 20px; font-weight: 700; margin-top: 14px; }
    .desc { font-size: 13.5px; color: var(--muted); line-height: 1.65; margin-top: 8px; }
    .stats { display: flex; flex-wrap: wrap; gap: 8px; font-family: ui-monospace, Consolas, monospace; font-size: 11.5px; color: #cbd5e1; margin-bottom: 16px; }
    .stat { background: rgba(9,13,22,0.6); border: 1px solid var(--border); padding: 4px 10px; border-radius: 6px; }
    .cta-btn {
      display: flex; align-items: center; justify-content: center; gap: 6px; width: 100%;
      padding: 12px 16px; border-radius: 10px; text-decoration: none; font-size: 14px; font-weight: 700;
      transition: all 0.16s ease; text-align: center;
    }
    .cta-cyan { background: rgba(56,189,248,0.16); color: #7dd3fc; border: 1px solid rgba(56,189,248,0.42); }
    .cta-cyan:hover { background: rgba(56,189,248,0.28); color: #fff; }
    footer { margin-top: 28px; text-align: center; font-size: 12px; color: #64748b; }
  </style>
</head>
<body>
  <div class="wrap">
    <div class="hero">
      <div class="badge">Stellaris 原版脚本全自动解析 · 零手写规则 · 零 CDN 离线可用</div>
      <h1>Stellaris（群星）科技树与飞升图谱</h1>
      <p class="sub">直接解析 Steam 原版游戏脚本与简中本地化文件，自动生成《群星 (Stellaris)》交互式科技树与飞升条件静态网页。</p>
    </div>
    <div class="card">
      <div>
        <div class="card-top">
          <div class="icon" style="background:linear-gradient(135deg,#0284c7,#6366f1);">★</div>
          <span class="tag" style="background:rgba(16,185,129,0.16);color:#6ee7b7;border:1px solid rgba(16,185,129,0.4);">已上线 · __STELLARIS_VER__</span>
        </div>
        <div class="title">Stellaris（群星）科技树与飞升</div>
        <p class="desc" id="portalDesc">涵盖工程学、物理学、社会学与飞升四大交互视图，支持 AND/OR 多前置传导、跨学科对称桥接与直达跳转、定居/游牧与舰船路线筛选、抽卡权重模拟、三大学科零重建秒切及中英双语无缝切换。</p>
      </div>
      <div>
        <div class="stats">
          <span class="stat">__TECH_CNT__ 科技</span>
          <span class="stat">__AP_CNT__ 飞升</span>
          <span class="stat">__BLD_CNT__ 建筑</span>
        </div>
        <a class="cta-btn cta-cyan" href="./stellaris/index.html">★ 进入科技树与飞升图谱 →</a>
      </div>
    </div>
    <footer>由 build_stellaris.py 自动构建 · 支持 GitHub Pages 与本地 file:// 双击离线打开</footer>
  </div>
  <div style="text-align:center;margin-top:24px;font-size:12px;color:#64748b;">非官方粉丝工具 · Stellaris 游戏数据与图标素材版权归 Paradox Interactive AB 所有</div>
<!-- Cloudflare Web Analytics --><script type='module' src='https://static.cloudflareinsights.com/beacon.min.js' data-cf-beacon='{"token": "8b89c25ace4e4b528c82733f1c25bccc"}'></script><!-- End Cloudflare Web Analytics -->
</body>
</html>
"""


def collect_referenced_icons(dataset: dict[str, Any]) -> list[str]:
    refs: set[str] = set()
    for n in dataset.get('nodes', []):
        if n.get('icon'):
            refs.add(n['icon'])
        for b in n.get('unlocked_buildings', []):
            if b.get('icon'):
                refs.add(b['icon'])
        for u in n.get('unlocked_items', []):
            if u.get('icon'):
                refs.add(u['icon'])
    return sorted(refs)


def copy_referenced_icons(dataset: dict[str, Any], stellaris_dir: Path, out_icons_dir: Path) -> int:
    src_root = stellaris_dir / 'icons'
    if not src_root.exists():
        return 0
    copied = 0
    for rel in collect_referenced_icons(dataset):
        src_file = src_root / rel
        if src_file.is_file():
            dst_file = out_icons_dir / rel
            dst_file.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_file, dst_file)
            copied += 1
    return copied


def split_lang_pack(pack: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """Split a full language pack into a lightweight core pack (canvas + UI) and a lazy detail pack (drawer + conditions)."""
    core_nodes: dict[str, dict[str, Any]] = {}
    detail_nodes: dict[str, dict[str, Any]] = {}
    for nid, nd in (pack.get('nodes') or {}).items():
        c_nd: dict[str, Any] = {
            'name': nd.get('name', nid),
            'cat': nd.get('cat', ''),
            'desc': (nd.get('desc') or '')[:120],
        }
        d_nd: dict[str, Any] = {}
        if nd.get('desc') and len(nd['desc']) > 120:
            d_nd['desc'] = nd['desc']
        if nd.get('eff'):
            d_nd['eff'] = nd['eff']
        if nd.get('blds'):
            c_nd['blds'] = {bid: {'name': b.get('name', bid)} for bid, b in nd['blds'].items()}
            d_nd['blds'] = nd['blds']
        if nd.get('unlocks'):
            c_nd['unlocks'] = {uid: {'name': u.get('name', uid), 'type': u.get('type', '')} for uid, u in nd['unlocks'].items()}
            d_nd['unlocks'] = nd['unlocks']
        core_nodes[nid] = c_nd
        if d_nd:
            detail_nodes[nid] = d_nd
    core_pack = {
        'meta': pack.get('meta', {}),
        'ui': pack.get('ui', {}),
        'areas': pack.get('areas', {}),
        'nodes': core_nodes,
    }
    detail_pack = {
        'nodes': detail_nodes,
        'condLoc': pack.get('condLoc', {}),
    }
    return core_pack, detail_pack


def compile_lang_pack_js(lang_code: str, pack: dict[str, Any]) -> str:
    payload = json.dumps(pack, ensure_ascii=False, separators=(',', ':'))
    code_json = json.dumps(lang_code)
    return f'window.__STELLARIS_LANGS__=window.__STELLARIS_LANGS__||{{}};window.__STELLARIS_LANGS__[{code_json}]={payload};\n'


def compile_lang_detail_pack_js(lang_code: str, detail_pack: dict[str, Any]) -> str:
    payload = json.dumps(detail_pack, ensure_ascii=False, separators=(',', ':'))
    code_json = json.dumps(lang_code)
    return f'window.__STELLARIS_LANG_DETAILS__=window.__STELLARIS_LANG_DETAILS__||{{}};window.__STELLARIS_LANG_DETAILS__[{code_json}]={payload};\n'


def compile_stellaris_page(dataset: dict[str, Any], icon_mode: str = 'relative') -> str:
    icon_base = './icons/' if icon_mode == 'copy' else '../data/stellaris/icons/'
    slim_nodes = []
    for n in dataset['nodes']:
        slim_blds = [{'id': b['id'], 'icon': b.get('icon', '')} for b in (n.get('unlocked_buildings') or [])]
        slim_unlocks = [{'id': u['id'], 'kind': u.get('kind', ''), 'icon': u.get('icon', '')} for u in (n.get('unlocked_items') or [])]
        slim_nodes.append({
            'id': n['id'],
            'kind': n['kind'],
            'icon': n.get('icon', ''),
            'area': n['area'],
            'tier': n['tier'],
            'catId': n.get('category') or '',
            'cost': n.get('cost', 0),
            'weight': n.get('weight', 0),
            'rare': bool(n.get('is_rare')),
            'dangerous': bool(n.get('is_dangerous')),
            'start': bool(n.get('start_tech')),
            'nomad': n.get('nomad_mode', 'both'),
            'ship': n.get('ship_mode', 'both'),
            'pAnd': n.get('prereq_and', []),
            'pOr': n.get('prereq_or_groups', []),
            'pot': n.get('potential_ast', []),
            'pos': n.get('possible_ast', []),
            'zLocks': n.get('zero_locks', []),
            'wMods': n.get('weight_mods', [])[:14],
            'apLinks': n.get('ap_links', []),
            'exAps': n.get('excludes_aps', []),
            'reqApCnt': n.get('req_ap_count'),
            'blds': slim_blds,
            'unlocks': slim_unlocks,
            'src': n.get('source_file', ''),
        })
    meta = dict(dataset['meta'])
    meta['icon_mode'] = icon_mode
    meta['icon_base'] = icon_base
    payload = {
        'meta': meta,
        'langManifest': dataset.get('lang_manifest', []),
        'nodes': slim_nodes,
        'edges': dataset['edges'],
    }
    embedded = json.dumps(payload, ensure_ascii=False, separators=(',', ':'))
    return HTML_TEMPLATE.replace('__EMBEDDED_JSON__', embedded)


def find_game_dir(repo_root: Path, game_name: str) -> Path | None:
    for cand in (repo_root / 'data' / game_name, repo_root / game_name):
        if (cand / 'common').exists():
            return cand
    return None


def main() -> None:
    parser = argparse.ArgumentParser(description='Build static GitHub Pages Stellaris tech tree site (docs/) from Stellaris game data.')
    parser.add_argument('--repo', type=Path, default=Path(__file__).resolve().parent, help='Repository root directory')
    parser.add_argument('--stellaris-dir', type=Path, default=None, help='Override path to stellaris data folder')
    parser.add_argument(
        '--icon-mode',
        choices=('relative', 'copy'),
        default='copy',
        help='Icon path mode: relative (../data/stellaris/icons/) or copy (copy referenced .webp into docs/icons/, default)',
    )
    args = parser.parse_args()

    repo_root = args.repo.resolve()
    docs_dir = repo_root / 'docs'
    docs_dir.mkdir(parents=True, exist_ok=True)

    stellaris_dir = args.stellaris_dir.resolve() if args.stellaris_dir else find_game_dir(repo_root, 'stellaris')
    if not stellaris_dir:
        raise SystemExit(f'Stellaris data directory not found (checked {repo_root / "data" / "stellaris"} and {repo_root / "stellaris"})')

    print(f'[1/2] Parsing Stellaris game scripts: {stellaris_dir}')
    dataset = build_dataset(stellaris_dir)
    dataset['meta']['icon_mode'] = args.icon_mode
    dataset['meta']['icon_base'] = './icons/' if args.icon_mode == 'copy' else '../data/stellaris/icons/'
    if args.icon_mode == 'copy':
        copied = copy_referenced_icons(dataset, stellaris_dir, docs_dir / 'icons')
        dataset['meta']['icons_copied'] = copied
        print(f'      [--icon-mode=copy] Copied {copied} referenced .webp icons to {docs_dir / "icons"}')
    graph_export = {k: v for k, v in dataset.items() if k != 'lang_packs'}
    (docs_dir / 'graph.json').write_text(json.dumps(graph_export, ensure_ascii=False, indent=2), encoding='utf-8')
    langs_dir = docs_dir / 'langs'
    langs_dir.mkdir(parents=True, exist_ok=True)
    written_lang_files: list[str] = []
    lang_hashes: dict[str, tuple[str, str]] = {}
    for lcode, lpack in (dataset.get('lang_packs') or {}).items():
        core_pack, detail_pack = split_lang_pack(lpack)
        lpath = langs_dir / f'lang_{lcode}.js'
        dpath = langs_dir / f'lang_{lcode}_detail.js'
        lcontent = compile_lang_pack_js(lcode, core_pack)
        dcontent = compile_lang_detail_pack_js(lcode, detail_pack)
        lpath.write_text(lcontent, encoding='utf-8')
        dpath.write_text(dcontent, encoding='utf-8')
        lang_hashes[lcode] = (
            hashlib.md5(lcontent.encode('utf-8')).hexdigest()[:8],
            hashlib.md5(dcontent.encode('utf-8')).hexdigest()[:8],
        )
        written_lang_files.append(lpath.name)
    for m_entry in (dataset.get('lang_manifest') or []):
        hh = lang_hashes.get(m_entry.get('code', ''))
        if hh:
            m_entry['file'] = f"./langs/lang_{m_entry['code']}.js?v={hh[0]}"
            m_entry['detailFile'] = f"./langs/lang_{m_entry['code']}_detail.js?v={hh[1]}"
    legacy_en = docs_dir / 'lang_en.js'
    if legacy_en.exists():
        legacy_en.unlink()
    html = compile_stellaris_page(dataset, icon_mode=args.icon_mode)
    (docs_dir / 'index.html').write_text(html, encoding='utf-8')
    print(f'[2/2] Generated docs/index.html, {len(written_lang_files)} language packs ({", ".join(written_lang_files)}), and graph.json -> {json.dumps(dataset["meta"], ensure_ascii=False)}')


if __name__ == '__main__':
    main()
