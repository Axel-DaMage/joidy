#!/usr/bin/env python3
"""Generate the reactive icon-pack infrastructure (#icon-packs-global).

Scans src/ for every lucide icon the app uses, then regenerates:
  - src/lib/icons/lucideSet.gen.ts    — canonical lucide components (sync map)
  - src/lib/icons/phosphorSet.gen.ts  — phosphor equivalents keyed by lucide name
  - src/lib/icons/wrappers/<Name>.svelte — thin reactive wrappers (same export
    names as lucide-svelte, so migrating a file is an import-path rewrite)
  - src/lib/icons/index.ts            — barrel re-exporting all wrappers

Re-run after adding a new lucide import anywhere in src/.
"""
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, 'src')
OUT = os.path.join(SRC, 'lib', 'icons')
LUCIDE_DIST = os.path.join(ROOT, 'node_modules', 'lucide-svelte', 'dist', 'icons')
PHOSPHOR_LIB = os.path.join(ROOT, 'node_modules', 'phosphor-svelte', 'lib')

# Dynamic-only names: icons referenced as data strings (nav items, streak
# suggestions, achievements, strava sports, github badges, command-palette
# actions, iconSuggest keywords, icon picker) — never statically imported, so
# the scan cannot see them. Extend when adding such features.
EXTRA_NAMES = ['Apple', 'Banknote', 'BarChart', 'Bike', 'Book', 'BookOpen', 'Camera', 'Circle', 'ClipboardList', 'Cloud', 'CloudDownload', 'CloudOff', 'Coffee', 'Command', 'Droplets', 'Dumbbell', 'File', 'FileCode', 'FileDown', 'Files', 'FlameKindling', 'Flower2', 'Folder', 'Footprints', 'GitBranch', 'GraduationCap', 'Hash', 'HeartPulse', 'Home', 'House', 'Info', 'Keyboard', 'LayoutDashboard', 'LayoutGrid', 'Leaf', 'Library', 'Minimize2', 'Monitor', 'Mountain', 'Network', 'Package', 'PawPrint', 'Pen', 'PenLine', 'Plane', 'Plug', 'Redo2', 'Sailboat', 'Scale', 'Shield', 'Smartphone', 'SunMoon', 'TreeDeciduous', 'Undo2', 'Upload', 'Waves']

# lucide v1 renames that the app still references by their legacy names.
# Key: legacy name as used in app code. Value: canonical lucide v1 name.
RENAMES = {
    'AlertTriangle': 'TriangleAlert',
    'BarChart': 'ChartColumn',
    'CheckCircle2': 'CircleCheckBig',
    'FilePlus2': 'FilePlus',
    'Home': 'House',
    'XCircle': 'CircleX',
}

# lucide canonical name -> phosphor component name (hand-curated semantics).
# Names not present here but identical in phosphor resolve by exact match;
# anything unresolved falls back to the lucide rendering.
PHOSPHOR_MAP = {
    'Activity': 'Pulse', 'AlarmClock': 'Alarm', 'TriangleAlert': 'Warning',
    'Apple': 'Orange', 'ArchiveRestore': 'Archive', 'ArrowDownToLine': 'ArrowLineDown',
    'ArrowUpDown': 'ArrowsDownUp', 'AtSign': 'At', 'Award': 'Medal', 'Ban': 'Prohibit',
    'Banknote': 'Money', 'ChartColumn': 'ChartBar', 'BellRing': 'BellRinging',
    'Bike': 'Bicycle', 'Bold': 'TextB', 'Box': 'Package', 'Building2': 'Buildings',
    'CalendarClock': 'CalendarDot', 'CalendarDays': 'Calendar', 'CalendarRange': 'CalendarBlank',
    'ChartNoAxesColumn': 'ChartBar', 'CheckCheck': 'Checks', 'CircleCheckBig': 'CheckCircle',
    'CircleCheck': 'CheckCircle', 'ChevronDown': 'CaretDown', 'ChevronLeft': 'CaretLeft',
    'ChevronRight': 'CaretRight', 'ChevronUp': 'CaretUp', 'ChevronsUpDown': 'CaretUpDown',
    'CircleDot': 'Circle', 'ClipboardList': 'Clipboard', 'Clock3': 'Clock',
    'ClockPlus': 'ClockCountdown', 'CloudDownload': 'CloudArrowDown', 'CloudOff': 'CloudSlash',
    'CodeXml': 'Code', 'CornerDownLeft': 'ArrowElbowDownLeft', 'Droplets': 'Drop',
    'Dumbbell': 'Barbell', 'ExternalLink': 'ArrowSquareOut', 'EyeOff': 'EyeSlash',
    'FilePen': 'FileText', 'FilePlus': 'FilePlus', 'FlameKindling': 'Fire',
    'FlaskConical': 'Flask', 'Flower2': 'Flower', 'Focus': 'Crosshair',
    'FolderGit2': 'GitBranch', 'FolderRoot': 'Folder', 'FolderTree': 'FolderOpen',
    'FolderX': 'FolderMinus', 'GitCommitHorizontal': 'GitCommit', 'GitCompare': 'GitDiff',
    'Goal': 'FlagCheckered', 'Grid2x2': 'GridFour', 'GripVertical': 'DotsSixVertical',
    'Heading1': 'TextHOne', 'Heading2': 'TextHTwo', 'Heading3': 'TextHThree',
    'HeartPulse': 'Heartbeat', 'History': 'ClockCounterClockwise', 'House': 'House',
    'Inbox': 'Tray', 'Italic': 'TextItalic', 'Languages': 'Translate', 'Layers': 'Stack',
    'LayoutDashboard': 'SquaresFour', 'LayoutGrid': 'GridFour', 'Library': 'Books',
    'ListFilter': 'Funnel', 'ListMusic': 'Playlist', 'ListOrdered': 'ListNumbers',
    'ListTodo': 'ListChecks', 'Loader': 'CircleNotch', 'LoaderCircle': 'CircleNotch',
    'LogOut': 'SignOut', 'Mail': 'Envelope', 'MailOpen': 'EnvelopeOpen', 'Map': 'MapTrifold',
    'Maximize': 'ArrowsOut', 'Mountain': 'Mountains', 'MoveRight': 'ArrowRight',
    'Music': 'MusicNote', 'NotebookPen': 'Notebook', 'PanelsTopLeft': 'Sidebar',
    'PartyPopper': 'Confetti', 'PenLine': 'PencilLine', 'PenTool': 'PenNib',
    'Pin': 'PushPin', 'PinOff': 'PushPinSlash', 'Plane': 'Airplane', 'Quote': 'Quotes',
    'RefreshCw': 'ArrowsClockwise', 'Repeat1': 'RepeatOnce', 'Reply': 'ArrowBendUpLeft',
    'RotateCcw': 'ArrowCounterClockwise', 'Route': 'Path', 'Save': 'FloppyDisk',
    'Scale': 'Scales', 'Search': 'MagnifyingGlass', 'Send': 'PaperPlaneTilt',
    'Settings': 'Gear', 'Share2': 'ShareNetwork', 'Smile': 'Smiley', 'Sparkles': 'Sparkle',
    'Sprout': 'Plant', 'SquareCheckBig': 'CheckSquare', 'SquarePen': 'NotePencil',
    'StickyNote': 'Note', 'Strikethrough': 'TextStrikethrough', 'SunMoon': 'SunHorizon',
    'Sunrise': 'SunHorizon', 'Sunset': 'SunHorizon', 'Trash2': 'Trash',
    'TreeDeciduous': 'Tree', 'TrendingDown': 'TrendDown', 'TrendingUp': 'TrendUp',
    'Type': 'TextAa', 'Unlink': 'LinkBreak', 'UserRound': 'User', 'Zap': 'Lightning',
    'CheckCircle': 'CheckCircle', 'Home': 'House', 'BarChart': 'ChartBar',
    'FilePlus2': 'FilePlus', 'XCircle': 'XCircle', 'AlertTriangle': 'Warning',
}


KEBAB_OVERRIDES = {'Grid3x3': 'grid-3x3'}


def kebabize(name):
    if name in KEBAB_OVERRIDES:
        return KEBAB_OVERRIDES[name]
    out = ''
    for i, ch in enumerate(name):
        if ch.isupper() and i > 0:
            out += '-'
        out += ch.lower()
    out = re.sub(r'([a-z])(\d)', r'\1-\2', out)
    return out


def scan_used_names():
    used = set()
    for root, _dirs, files in os.walk(SRC):
        if 'lib/icons' in root.replace('\\', '/'):
            continue
        for f in files:
            if not f.endswith(('.svelte', '.ts')):
                continue
            try:
                content = open(os.path.join(root, f), encoding='utf-8').read()
            except OSError:
                continue
            for m in re.finditer(r"from 'lucide-svelte/icons/([a-z0-9-]+)'", content):
                used.add(''.join(w.capitalize() for w in m.group(1).split('-')))
            for m in re.finditer(r"import\s*\{([^}]+)\}\s*from '(?:lucide-svelte|\$lib/icons)'", content):
                for part in m.group(1).split(','):
                    part = part.strip()
                    if part:
                        used.add(part.split(' as ')[0].strip())
    used.discard('')
    return sorted(used)


def main():
    lucide_files = {f[:-7] for f in os.listdir(LUCIDE_DIST)
                    if f.endswith('.svelte') and not f.endswith('.d.ts')}
    phosphor_names = {f[:-7] for f in os.listdir(PHOSPHOR_LIB)
                      if f.endswith('.svelte') and not f.endswith('Icon.svelte')}

    used = sorted(set(scan_used_names()) | set(EXTRA_NAMES))
    canonical = {}  # canonical lucide name -> kebab file
    problems = []
    for name in used:
        canon = RENAMES.get(name, name)
        kebab = kebabize(canon)
        if kebab not in lucide_files:
            problems.append(f'{name} (canonical {canon}, file {kebab})')
            continue
        canonical[canon] = kebab
    if problems:
        print('UNRESOLVABLE lucide names:', *problems, sep='\n  ')
        sys.exit(1)

    # phosphor resolution per canonical lucide name
    ph_entries = {}  # canonical lucide name -> phosphor component name
    for canon in sorted(canonical):
        target = PHOSPHOR_MAP.get(canon, canon if canon in phosphor_names else None)
        if target and target in phosphor_names:
            ph_entries[canon] = target
    print(f'lucide canonical: {len(canonical)}, phosphor mapped: {len(ph_entries)}')

    os.makedirs(os.path.join(OUT, 'wrappers'), exist_ok=True)

    # ── lucideSet.gen.ts ──
    lines = ['// GENERATED by scripts/generate_icon_sets.py — do not edit by hand.', '']
    for canon in sorted(canonical):
        lines.append(f"import {canon} from 'lucide-svelte/icons/{canonical[canon]}';")
    lines += [
        '',
        '// eslint-disable-next-line @typescript-eslint/no-explicit-any -- generated map of heterogeneous legacy SvelteComponent classes',
        'export const LUCIDE_SET: Record<string, any> = {',
    ]
    for canon in sorted(canonical):
        lines.append(f'  {canon},')
    lines += ['};', '']
    open(os.path.join(OUT, 'lucideSet.gen.ts'), 'w').write('\n'.join(lines))

    # ── phosphorSet.gen.ts ──
    lines = ['// GENERATED by scripts/generate_icon_sets.py — do not edit by hand.', '',
             '// Keyed by canonical lucide name; values are phosphor-svelte components.', '']
    imp_names = {}
    for canon, ph in sorted(ph_entries.items()):
        alias = f'P_{canon}'
        imp_names[canon] = alias
        lines.append(f"import {alias} from 'phosphor-svelte/lib/{ph}';")
    lines += [
        '',
        '// eslint-disable-next-line @typescript-eslint/no-explicit-any -- generated map of heterogeneous legacy SvelteComponent classes',
        'export const PHOSPHOR_SET: Record<string, any> = {',
    ]
    for canon in sorted(ph_entries):
        lines.append(f'  {canon}: {imp_names[canon]},')
    lines += ['};', '']
    open(os.path.join(OUT, 'phosphorSet.gen.ts'), 'w').write('\n'.join(lines))

    # ── wrappers ── keyed by the name the app uses (incl. legacy aliases)
    wrapper_names = sorted(set(used) | set(canonical))
    for name in wrapper_names:
        body = (
            '<script lang="ts">\n'
            "  import IconBase from '../IconBase.svelte';\n"
            "  import type { IconProps } from '../types';\n"
            '  const props: IconProps = $props();\n'
            '</script>\n\n'
            f'<IconBase name="{name}" {{...props}} />\n'
        )
        open(os.path.join(OUT, 'wrappers', f'{name}.svelte'), 'w').write(body)

    # prune wrappers for icons no longer referenced — wrappers/ is fully
    # generated, so anything left over is stale and would drift the tree.
    wrappers_dir = os.path.join(OUT, 'wrappers')
    for f in os.listdir(wrappers_dir):
        if f.endswith('.svelte') and f[:-7] not in wrapper_names:
            os.remove(os.path.join(wrappers_dir, f))
            print(f'pruned stale wrapper: {f}')

    # ── index.ts barrel ──
    lines = ['// GENERATED by scripts/generate_icon_sets.py — do not edit by hand.',
             '// Drop-in replacements for lucide-svelte exports, reactive to the',
             '// active icon pack. Import icons from here, never from lucide-svelte.', '']
    for name in wrapper_names:
        lines.append(f"export {{ default as {name} }} from './wrappers/{name}.svelte';")
    lines.append('')
    open(os.path.join(OUT, 'index.ts'), 'w').write('\n'.join(lines))
    print(f'wrappers: {len(wrapper_names)}')


if __name__ == '__main__':
    main()
