import ast
import inspect
import json
import os
import re
import sys

from core.language_registry import PYTHON_COMPLETION_EXTENSIONS
from multi_script_editor import managers


class CompletionItem:
    def __init__(
        self,
        name,
        complete,
        comp_type,
        docstring_val="",
        prefix_length=0,
        docstring_loader=None,
        end_char=None,
    ):
        self.name = name
        self.complete = complete
        self.type = comp_type
        self._docstring = docstring_val
        self._docstring_loader = docstring_loader
        self.prefix_length = prefix_length
        self.end_char = end_char

    def get_completion_prefix_length(self):
        return self.prefix_length

    def docstring(self):
        if self._docstring_loader is not None:
            loader = self._docstring_loader
            self._docstring_loader = None
            try:
                self._docstring = loader()
            except Exception:
                self._docstring = ""
        return self._docstring


class AutocompleteProvider:
    def __init__(self):
        # Lazy load jedi to avoid heavy startup overhead if possible
        self._jedi = None

    def _get_jedi(self):
        if self._jedi is None:
            import jedi
            self._jedi = jedi
        return self._jedi

    @staticmethod
    def _completion_namespace(text, line, namespace):
        resolved = dict(namespace or {})
        source = '\n'.join(text.splitlines()[:max(line - 1, 0)])
        if not source.strip():
            return resolved
        if not re.search(r'(?:^|;)\s*(?:import|from)\s', source, re.M):
            return resolved

        try:
            statements = ast.parse(source).body
        except SyntaxError:
            return resolved

        missing = object()
        for statement in statements:
            if isinstance(statement, ast.Import):
                for alias in statement.names:
                    value = sys.modules.get(alias.name, missing)
                    if value is missing:
                        continue
                    if alias.asname:
                        resolved[alias.asname] = value
                    else:
                        root_name = alias.name.partition('.')[0]
                        root = sys.modules.get(root_name, missing)
                        if root is not missing:
                            resolved[root_name] = root
                continue

            if (
                not isinstance(statement, ast.ImportFrom)
                or statement.level
                or not statement.module
            ):
                continue

            parent = sys.modules.get(statement.module)
            for alias in statement.names:
                if alias.name == '*':
                    continue
                value = sys.modules.get(
                    statement.module + '.' + alias.name,
                    missing,
                )
                if value is missing and parent is not None:
                    value = vars(parent).get(alias.name, missing)
                if value is not missing:
                    resolved[alias.asname or alias.name] = value

        return resolved

    @staticmethod
    def _runtime_completions(text, line, column, namespace):
        lines = text.splitlines()
        if line < 1 or line > len(lines):
            return []

        missing = object()
        current_line = lines[line - 1][:column]
        from_import = re.match(
            r'^\s*from\s+([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)'
            r'\s+import\s*([A-Za-z_]\w*)?$',
            current_line,
        )
        if from_import:
            module_name, prefix = from_import.groups()
            value = sys.modules.get(module_name, missing)
        else:
            member = re.search(
                r'\b([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)\.'
                r'([A-Za-z_]\w*)?$',
                current_line,
            )
            if not member:
                return []
            path, prefix = member.groups()
            parts = path.split('.')
            value = namespace.get(parts[0], missing)
            try:
                for part in parts[1:]:
                    value = getattr(value, part)
            except Exception:
                return []

        if value is missing:
            return []
        try:
            names = dir(value)
        except Exception:
            return []

        members = getattr(value, '__dict__', {})
        items = []
        prefix = prefix or ''
        for name in names:
            if not name.startswith(prefix):
                continue
            member = members.get(name, missing)
            comp_type = (
                'class' if isinstance(member, type)
                else 'function' if callable(member)
                else 'statement'
            )
            items.append(CompletionItem(
                name=name,
                complete=name[len(prefix):],
                comp_type=comp_type,
                prefix_length=len(prefix),
                docstring_loader=(
                    lambda obj=value, attr=name:
                    getattr(obj, attr).__doc__ or ''
                ),
            ))
        return items

    _ASSIGN_OPERATORS = frozenset({
        '=', '+=', '-=', '*=', '@=', '/=', '//=', '%=', '**=',
        '&=', '|=', '^=', '>>=', '<<=',
    })

    @staticmethod
    def _is_builtins_dict_class(jedi_class):
        return any(
            base.py__name__() == 'dict'
            and base.get_qualified_names() == ('dict',)
            and base.get_root_context().is_builtins_module()
            for base in jedi_class.py__mro__()
        )

    @staticmethod
    def _open_multiline_quote(prior_lines):
        quote = None
        for prior_line in prior_lines:
            prior_line = prior_line.rstrip('\r')
            idx = 0
            escape = False
            length = len(prior_line)
            while idx < length:
                ch = prior_line[idx]
                if quote:
                    if escape:
                        escape = False
                    elif ch == '\\':
                        escape = True
                    elif prior_line.startswith(quote, idx):
                        idx += len(quote)
                        quote = None
                        continue
                    idx += 1
                    continue
                if prior_line[idx:idx + 3] in ('"""', "'''"):
                    quote = prior_line[idx:idx + 3]
                    idx += 3
                    continue
                if ch in ('"', "'"):
                    quote = ch
                elif ch == '#':
                    break
                idx += 1
            # Single-line quotes cannot span lines unless escaped by trailing \.
            if quote in ('"', "'") and not escape:
                quote = None
        return quote if quote in ('"""', "'''") else None

    @staticmethod
    def _replace_get_with_subscript(line_text, receiver_end, column=None, initial_quote=None):
        line_text = line_text.rstrip('\r')
        prefix = line_text[:receiver_end]
        pairs = {'(': ')', '[': ']', '{': '}'}
        closers = {')': '(', ']': '[', '}': '{'}
        stack = []
        quote = initial_quote
        escape = False
        idx = 0
        while idx < len(prefix):
            ch = prefix[idx]
            if quote:
                if escape:
                    escape = False
                elif ch == '\\':
                    escape = True
                elif prefix.startswith(quote, idx):
                    idx += len(quote)
                    quote = None
                    continue
                idx += 1
                continue
            if prefix[idx:idx + 3] in ('"""', "'''"):
                quote = prefix[idx:idx + 3]
                idx += 3
                continue
            if ch in ('"', "'"):
                quote = ch
            elif ch == '#':
                break
            elif ch in pairs:
                stack.append(pairs[ch])
            elif ch in closers and stack and stack[-1] == ch:
                stack.pop()
            idx += 1
        outer_quote = quote
        outer_escape = escape

        open_idx = line_text.find('(', receiver_end)
        suffix = ''
        if open_idx != -1:
            depth = 1
            arg_quote = None
            arg_escape = False
            idx = open_idx + 1
            while idx < len(line_text):
                ch = line_text[idx]
                if arg_quote:
                    if arg_escape:
                        arg_escape = False
                    elif ch == '\\':
                        arg_escape = True
                    elif (arg_quote in ('"', "'")
                          and line_text[idx:idx + 3] == arg_quote * 3):
                        # A single-char quote cannot match a triple quote; let
                        # column-based recovery preserve the triple-quote tail.
                        break
                    elif line_text.startswith(arg_quote, idx):
                        idx += len(arg_quote)
                        arg_quote = None
                        continue
                    idx += 1
                    continue
                if line_text[idx:idx + 3] in ('"""', "'''"):
                    arg_quote = line_text[idx:idx + 3]
                    idx += 3
                    continue
                if ch in ('"', "'"):
                    arg_quote = ch
                elif ch == '#':
                    break
                elif ch == '(':
                    depth += 1
                elif ch == ')':
                    depth -= 1
                    if depth == 0:
                        suffix = line_text[idx + 1:]
                        break
                idx += 1
            # If the user is mid-typing an unclosed key quote inside .get(,
            # resume after `column` to recover the closing ) or f-string tail.
            if depth > 0 and arg_quote is not None and column is not None and column > open_idx:
                depth = 1
                idx = column
                while idx < len(line_text):
                    ch = line_text[idx]
                    if outer_quote is not None and depth == 1 and (
                        ch == '}' or line_text.startswith(outer_quote, idx)
                    ):
                        suffix = line_text[idx:]
                        break
                    if ch == '(':
                        depth += 1
                    elif ch == ')':
                        depth -= 1
                        if depth == 0:
                            suffix = line_text[idx + 1:]
                            break
                    elif ch == '#' and outer_quote is None:
                        break
                    idx += 1

        # Scan suffix carrying quote state from prefix so f-string text like
        # `f"{CFG.get()} # tag"` or multiline `f'''...{CFG.get():#x}'''` is
        # never truncated at `#`, while a real trailing comment after an
        # unclosed enclosing call is stripped before appending closers.
        quote = outer_quote
        escape = outer_escape
        comment_idx = None
        idx = 0
        while idx < len(suffix):
            ch = suffix[idx]
            if quote:
                if escape:
                    escape = False
                elif ch == '\\':
                    escape = True
                elif suffix.startswith(quote, idx):
                    idx += len(quote)
                    quote = None
                    continue
                idx += 1
                continue
            if suffix[idx:idx + 3] in ('"""', "'''"):
                quote = suffix[idx:idx + 3]
                idx += 3
                continue
            if ch in ('"', "'"):
                quote = ch
            elif ch == '#':
                comment_idx = idx
                break
            elif ch in pairs:
                stack.append(pairs[ch])
            elif ch in closers and stack and stack[-1] == ch:
                stack.pop()
            idx += 1

        if stack:
            clean_suffix = suffix[:comment_idx].rstrip() if comment_idx is not None else suffix
            return prefix + '[0]' + clean_suffix + ''.join(reversed(stack))
        return prefix + '[0]' + suffix

    @staticmethod
    def _extract_subscript_key(atom_node):
        try:
            sub_node = ast.parse(
                atom_node.get_code(include_prefix=False), mode='eval'
            ).body
        except SyntaxError:
            return None, None
        if not (isinstance(sub_node, ast.Subscript)
                and isinstance(sub_node.value, (ast.Name, ast.Attribute))):
            return None, None
        target_dump = ast.dump(sub_node.value)
        try:
            key = ast.literal_eval(sub_node.slice)
        except (ValueError, TypeError):
            return target_dump, None
        return target_dump, key if isinstance(key, str) else None

    def _static_dict_keys(self, sub_script, line, receiver_end, fallback_script=None):
        keys = []
        try:
            sub_comps = sub_script.complete(
                line=line, column=receiver_end + 1, fuzzy=False
            )
            for comp in sub_comps:
                if comp.type != 'string':
                    continue
                try:
                    key = ast.literal_eval(comp.name)
                except (ValueError, SyntaxError):
                    continue
                if isinstance(key, str):
                    keys.append(key)
        except Exception:
            pass
        script = fallback_script if fallback_script is not None else sub_script
        try:
            queue = list(script.goto(line=line, column=receiver_end))
        except Exception:
            return keys
        visited = set()
        subscript_keys = []
        while queue:
            definition = queue.pop(0)
            if definition.module_path != script.path:
                continue
            pos = (definition.line, definition.column)
            if pos in visited:
                continue
            visited.add(pos)
            tree_name = getattr(definition._name, 'tree_name', None)
            if tree_name is None:
                continue
            stmt = tree_name.get_definition()
            if stmt is None:
                # Walk backward across subscript mutations (=, +=, |=, annassign,
                # chained assignments) so dict subclasses reach their constructor.
                parent = tree_name.parent
                atom = parent.parent if (parent is not None and parent.type == 'trailer') else parent
                if (atom is not None and atom.type == 'atom_expr'
                        and atom.parent is not None and atom.parent.type == 'expr_stmt'):
                    siblings = atom.parent.children
                    atom_idx = siblings.index(atom)
                    after = siblings[atom_idx + 1:]
                    has_assign_op = any(
                        child.type == 'operator' and child.value in self._ASSIGN_OPERATORS
                        for child in after
                    )
                    annassign = next(
                        (child for child in after if child.type == 'annassign'), None
                    )
                    is_lhs = has_assign_op or annassign is not None
                    assigns_key = has_assign_op or (
                        annassign is not None
                        and any(
                            child.type == 'operator' and child.value == '='
                            for child in annassign.children
                        )
                    )
                    if is_lhs:
                        if assigns_key:
                            target_dump, key = self._extract_subscript_key(atom)
                            if key is not None:
                                subscript_keys.append(key)
                            if target_dump is not None:
                                # Also collect earlier chained LHS subscripts targeting
                                # the same dict in this expr_stmt (e.g. c['a'] = c['b'] = 1).
                                for prev in reversed(siblings[:atom_idx]):
                                    if prev.type != 'atom_expr':
                                        continue
                                    prev_dump, prev_key = self._extract_subscript_key(prev)
                                    if prev_dump == target_dump and prev_key is not None:
                                        subscript_keys.append(prev_key)
                        try:
                            queue.extend(script.goto(
                                line=definition.line,
                                column=definition.column + len(tree_name.value),
                            ))
                        except Exception:
                            pass
                continue
            # Read later literal updates in the same scope without calling user code.
            is_bare_name = tree_name.parent is None or tree_name.parent.type != 'trailer'
            container = stmt.parent if is_bare_name else None
            if container is not None and container.type in ('simple_stmt', 'error_node'):
                container = container.parent
            for sibling in getattr(container, 'children', ()):
                if sibling.end_pos <= stmt.end_pos or sibling.start_pos >= (line, receiver_end):
                    continue
                # Parso already parsed the document; reject unrelated statements cheaply.
                if sibling.type == 'simple_stmt':
                    candidates = sibling.children
                elif sibling.type == 'error_node':
                    # Only inspect completed semicolon-delimited prefix statements
                    # so inner/nested expressions inside error_node cannot leak.
                    candidates = []
                    children = sibling.children
                    for idx in range(0, len(children) - 1, 2):
                        sep = children[idx + 1]
                        if sep.type != 'operator' or sep.value != ';':
                            break
                        candidates.append(children[idx])
                else:
                    candidates = (sibling,)
                for candidate in candidates:
                    if candidate.type != 'atom_expr':
                        continue
                    if not (stmt.end_pos <= candidate.start_pos < (line, receiver_end)):
                        continue
                    first = candidate.get_first_leaf()
                    if first is None or first.value != tree_name.value:
                        continue
                    dot = first.get_next_leaf()
                    method = dot.get_next_leaf() if dot is not None else None
                    if dot is None or dot.value != '.' or method is None or method.value != 'update':
                        continue
                    try:
                        statements = ast.parse(candidate.get_code(include_prefix=False)).body
                    except (SyntaxError, ValueError):
                        continue
                    for update in statements:
                        call = update.value if isinstance(update, ast.Expr) else None
                        if not (isinstance(call, ast.Call)
                                and isinstance(call.func, ast.Attribute)
                                and call.func.attr == 'update'
                                and isinstance(call.func.value, ast.Name)
                                and call.func.value.id == tree_name.value):
                            continue
                        keys.extend(kw.arg for kw in call.keywords if kw.arg)
                        for arg in call.args:
                            try:
                                mapping = ast.literal_eval(arg)
                            except (ValueError, TypeError):
                                continue
                            if isinstance(mapping, dict):
                                keys.extend(key for key in mapping if isinstance(key, str))
                            elif isinstance(mapping, (list, tuple)):
                                if all(isinstance(pair, (list, tuple)) and len(pair) == 2
                                       for pair in mapping):
                                    keys.extend(pair[0] for pair in mapping
                                                if isinstance(pair[0], str))
            stmt_code = stmt.get_code(include_prefix=False)
            if stmt.type == 'param':
                stmt_code = stmt_code.rstrip().rstrip(',')
            try:
                node = ast.parse(stmt_code).body[0]
            except (SyntaxError, IndexError):
                continue
            rhs = None
            if (isinstance(node, ast.Assign)
                    and node.targets
                    and all(isinstance(target, (ast.Name, ast.Attribute)) for target in node.targets)):
                rhs = node.value
            elif isinstance(node, ast.AnnAssign) and node.value is not None:
                rhs = node.value
            elif (isinstance(node, ast.AugAssign)
                    and isinstance(node.op, ast.BitOr)
                    and isinstance(node.target, ast.Name)):
                rhs = node.value
                # Resolve before the mutation; Script.goto on its LHS returns itself.
                previous = definition._name.parent_context.goto(
                    tree_name, position=stmt.start_pos
                )
                queue.extend(type(definition)(script._inference_state, name)
                             for name in previous)
            if isinstance(rhs, ast.Dict):
                for key_node in rhs.keys:
                    if key_node is None:
                        continue
                    try:
                        key = ast.literal_eval(key_node)
                    except (ValueError, TypeError):
                        continue
                    if isinstance(key, str):
                        keys.append(key)
            elif isinstance(rhs, ast.Call):
                base_line, base_col = stmt.start_pos
                func = rhs.func
                try:
                    # Match ast.parse line splitting (\r\n, \r, \n only) before
                    # converting AST UTF-8 byte offsets to Unicode columns.
                    stmt_lines = re.split(r'\r\n|\r|\n', stmt_code)
                    func_line_text = stmt_lines[func.end_lineno - 1]
                    func_char_col = len(
                        func_line_text.encode('utf-8')[:func.end_col_offset].decode('utf-8')
                    )
                    func_line = base_line + func.end_lineno - 1
                    func_col = (base_col + func_char_col) if func.end_lineno == 1 else func_char_col
                    inferred_func = script.infer(line=func_line, column=func_col)
                    is_dict_ctor = bool(inferred_func) and all(
                        val.is_class() and self._is_builtins_dict_class(val)
                        for item in inferred_func
                        for val in item._name.infer())
                except Exception:
                    is_dict_ctor = False
                if not is_dict_ctor:
                    continue
                for arg in rhs.args:
                    try:
                        mapping = ast.literal_eval(arg)
                    except (ValueError, TypeError):
                        continue
                    if isinstance(mapping, dict):
                        keys.extend(k for k in mapping if isinstance(k, str))
                for kw in rhs.keywords:
                    if kw.arg:
                        keys.append(kw.arg)
        if subscript_keys:
            keys.extend(reversed(subscript_keys))
        return keys

    def get_completions(self, text, line, column, namespace=None, fuzzy=True, context=None, prefer_single_quotes=False, runtime_only=False, static_only=False, search_paths=None):
        """
        Returns a list of CompletionItem objects.
        """
        comp_items = []
        lines = text.split('\n')
        before = lines[line - 1][:column]
        key_call = re.search(r'''\.get\(\s*(?:['"][^'"\n]*)?$''', before)
        if key_call:
            receiver = before[:key_call.start()]
            name = re.search(r'(?<!\.)\b([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)$', receiver)
            if name and receiver[:name.start()].rstrip().endswith('.'):
                name = None
            parts = name.group(1).split('.') if name else []
            live = bool(parts and namespace and parts[0] in namespace)
            value = namespace[parts[0]] if live else None
            if live:
                try:
                    for part in parts[1:]:
                        value = inspect.getattr_static(value, part)
                except (AttributeError, TypeError):
                    return None if runtime_only else []
            is_dict = isinstance(value, dict) if live else False
            if live and not is_dict:
                return None if runtime_only else []
            sub_script = None
            fallback_script = None
            if not live and not runtime_only:
                try:
                    jedi = self._get_jedi()
                    project = (
                        jedi.Project(os.getcwd(), added_sys_path=search_paths)
                        if search_paths is not None else None
                    )
                    # Analyze the equivalent subscript without executing .get(),
                    # balancing enclosing delimiters on the cursor line and using
                    # an isolated virtual path to avoid mutating shared parso cache.
                    cursor_line = lines[line - 1]
                    initial_quote = (
                        self._open_multiline_quote(lines[:line - 1])
                        if ('"""' in cursor_line or "'''" in cursor_line) else None
                    )
                    sub_lines = list(lines)
                    sub_lines[line - 1] = self._replace_get_with_subscript(
                        cursor_line,
                        key_call.start(),
                        column=column,
                        initial_quote=initial_quote,
                    )
                    sub_text = '\n'.join(sub_lines)
                    sub_script = jedi.Script(
                        code=sub_text, path='__mse_dict_subscript__.py', project=project
                    )
                    inferred = sub_script.infer(line=line, column=key_call.start())
                    is_dict = bool(inferred) and all(
                        any(self._is_builtins_dict_class(val.py__class__())
                            for val in item._name.infer())
                        for item in inferred)
                    if not inferred:
                        fallback_script = jedi.Script(code=text, project=project)
                        inferred = fallback_script.infer(line=line, column=key_call.start())
                        is_dict = bool(inferred) and all(
                            any(self._is_builtins_dict_class(val.py__class__())
                                for val in item._name.infer())
                            for item in inferred)
                except Exception:
                    is_dict = False
            if not is_dict:
                return []
            argument = before[key_call.start():].split('(', 1)[1].lstrip()
            keys = (
                list(dict.keys(value))
                if live else self._static_dict_keys(
                    sub_script, line, key_call.start(), fallback_script=fallback_script)
            )
            quote = argument[:1] or ("'" if prefer_single_quotes else '"')
            prefix = argument[1:] if argument else ''
            items = []
            for key in (keys if live else dict.fromkeys(keys)):
                if not isinstance(key, str):
                    continue
                literal = json.dumps(key, ensure_ascii=False)
                if quote == "'":
                    literal = "'" + literal[1:-1].replace('\\"', '"').replace("'", "\\'") + "'"
                letters = iter(literal[1:-1].lower())
                matches = (all(char in letters for char in prefix.lower())
                           if fuzzy else literal[1:-1].startswith(prefix))
                if matches:
                    items.append(CompletionItem(
                        literal, None, 'string', prefix_length=len(argument)))
            return items or (None if live and runtime_only else [])
        context_completer = False

        preferred_quote = "'" if prefer_single_quotes else '"'
        other_quote = '"' if prefer_single_quotes else "'"
        if runtime_only and context not in managers.contextCompleters:
            runtime_items = self._runtime_completions(text, line, column, namespace or {})
            if runtime_items:
                return runtime_items
        current_line = text.split('\n')[line - 1][:column] if text else ''
        needs_runtime = context or re.search(r'\.|^\s*from\s', current_line)
        namespace = (
            self._completion_namespace(text, line, namespace)
            if not static_only and (not runtime_only or needs_runtime)
            else dict(namespace or {})
        )

        def format_quotes(name, complete, comp_type):
            if comp_type == 'string' or (len(name) >= 2 and name[0] in ('"', "'") and name[-1] in ('"', "'")):
                # Convert quotes in name
                if len(name) >= 2 and name[0] == other_quote and name[-1] == other_quote:
                    name = preferred_quote + name[1:-1] + preferred_quote
                # Convert quotes in complete
                if complete:
                    if len(complete) >= 2 and complete[0] == other_quote and complete[-1] == other_quote:
                        complete = preferred_quote + complete[1:-1] + preferred_quote
                    elif complete[0] == other_quote:
                        complete = preferred_quote + complete[1:]
                    elif complete[-1] == other_quote:
                        complete = complete[:-1] + preferred_quote
            return name, complete

        # 1. Try Context-Specific Completers (e.g., Maya, Nuke specific cmds)
        if not static_only and context and context in managers.contextCompleters:
            current_line_text = text.split('\n')[line - 1] if text else ''
            # We don't have exact cursor offset here easily, but managers used it roughly
            # The original code passed `line` string to contextCompleters.
            comp, extra = managers.contextCompleters[context](current_line_text, namespace)
            if comp or extra:
                context_completer = True
                for name, complete, end_char in (comp or []) + (extra or []):
                    name, complete = format_quotes(
                        name,
                        complete,
                        'statement',
                    )
                    comp_items.append(CompletionItem(
                        name,
                        complete,
                        'statement',
                        end_char=end_char,
                    ))
                
                if comp_items:
                    return comp_items

        runtime_items = [] if static_only else self._runtime_completions(
            text,
            line,
            column,
            namespace,
        )
        if runtime_items:
            return runtime_items

        # Complex live expressions must stay in the application's interpreter.
        live_roots = re.findall(r'\b([A-Za-z_]\w*)(?=[.\[(])', current_line)
        if runtime_only and not any(name in namespace for name in live_roots):
            return []

        # 2. Fallback to Jedi Autocompletion
        if not context_completer:
            jedi = self._get_jedi()
            project = None
            if search_paths is not None:
                project = jedi.Project(os.getcwd(), added_sys_path=search_paths)
            
            # Prepend autoImports if necessary
            offs = 0
            if context and context in managers.autoImport:
                autoImp = managers.autoImport.get(context, '')
                text = autoImp + text
                offs = len(autoImp.split('\n')) - 1
            
            # Shift the line number due to autoImports
            jedi_line = line + offs
            
            try:
                if namespace:
                    script = jedi.Interpreter(
                        text,
                        namespaces=[namespace],
                        project=project,
                    )
                else:
                    script = jedi.Script(code=text, project=project)
                    
                jedi_comps = script.complete(line=jedi_line, column=column, fuzzy=fuzzy)
                
                for c in jedi_comps:
                    # Filter out 'mro' as original code did
                    if c.name == 'mro':
                        continue
                    
                    prefix_len = 0
                    if hasattr(c, 'get_completion_prefix_length'):
                        prefix_len = c.get_completion_prefix_length()

                    name, complete = format_quotes(c.name, c.complete, c.type)

                    comp_items.append(CompletionItem(
                        name=name,
                        complete=complete,
                        comp_type=c.type,
                        prefix_length=prefix_len,
                        docstring_loader=c.docstring,
                    ))
            except Exception:
                pass

        # Filter completions for dictionary keys if inside brackets
        current_line_text = text.split('\n')[line - 1] if text else ''
        prefix = current_line_text[:column]
        if re.search(r'\w+\s*\[\s*[\'"]?\s*\w*$', prefix):
            string_comps = [c for c in comp_items if c.type == 'string' or (len(c.name) >= 2 and c.name[0] in ('"', "'") and c.name[-1] in ('"', "'"))]
            if string_comps:
                comp_items = string_comps

        return comp_items
