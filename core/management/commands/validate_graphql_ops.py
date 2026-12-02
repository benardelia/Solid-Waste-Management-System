"""
Validate every GraphQL operation a client sends against this server's schema.

    python manage.py validate_graphql_ops ../../Front_end/solidwaste-web/src
    python manage.py validate_graphql_ops ../../mobile_personal/wastemanagementapp/lib

Finds operations written as template/raw strings in .ts/.tsx/.js/.dart files,
expands simple `${NAME}` / `$_name` constants defined in the same file, and
reports unknown fields, wrong argument names and type mismatches. Exits 1 on
any invalid operation, so it can gate CI when the schema changes.
"""
import re
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from graphql import parse, validate

from SolidWasteManagementSystem.schema import schema

EXTENSIONS = {'.ts', '.tsx', '.js', '.jsx', '.dart'}

# JS/TS: `...`   Dart: r'''...''' or '''...'''
JS_STRING = re.compile(r'`((?:query|mutation|\s*\{)[^`]*)`')
DART_STRING = re.compile(r"(?:r)?'''(.*?)'''", re.S)
JS_CONST = re.compile(r'const (\w+) = `([^`]*)`')
DART_CONST = re.compile(r"static const String (\w+) = (?:r)?'''(.*?)'''", re.S)


def operations(path: Path):
    src = path.read_text(encoding='utf-8')
    if path.suffix == '.dart':
        consts = dict(DART_CONST.findall(src))
        for body in DART_STRING.findall(src):
            op = re.sub(r'\$(\w+)', lambda m: consts.get(m.group(1), m.group(0)), body).replace('\\$', '$')
            if re.match(r'\s*(query|mutation|\{)', op):
                yield op
    else:
        consts = dict(JS_CONST.findall(src))
        for body in JS_STRING.findall(src):
            op = re.sub(r'\$\{(\w+)\}', lambda m: consts.get(m.group(1), m.group(0)), body)
            if '${' not in op:
                yield op


class Command(BaseCommand):
    help = 'Validate client GraphQL operations against the schema.'

    def add_arguments(self, parser):
        parser.add_argument('paths', nargs='+')

    def handle(self, *args, paths, **options):
        total = invalid = 0
        for root in paths:
            root_path = Path(root)
            if not root_path.exists():
                raise CommandError(f'{root} does not exist')
            files = [root_path] if root_path.is_file() else [p for p in root_path.rglob('*') if p.suffix in EXTENSIONS and 'node_modules' not in p.parts]
            for f in sorted(files):
                for op in operations(f):
                    total += 1
                    try:
                        errors = validate(schema.graphql_schema, parse(op))
                    except Exception as exc:  # syntax error
                        errors = [exc]
                    if errors:
                        invalid += 1
                        first_line = ' '.join(op.split())[:100]
                        self.stdout.write(self.style.ERROR(f'{f}: {errors[0]}\n    {first_line}'))
        msg = f'{total} operation(s) checked, {invalid} invalid'
        if invalid:
            raise CommandError(msg)
        self.stdout.write(self.style.SUCCESS(msg))
