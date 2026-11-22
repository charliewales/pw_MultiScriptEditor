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

    @staticmethod
    def _is_builtins_dict_class(jedi_class):
        return any(
            base.py__name__() == 'dict'
            and base.get_qualified_names() == ('dict',)
            and base.get_root_context().is_builtins_module()
            for base in jedi_class.py__mro__()
        )

    def _static_dict_keys(self, jedi, script, lines, line, receiver_end, project=None):
        keys = []
        # Analyze the equivalent subscript without executing .get(), keeping
        # lines after the cursor and an isolated virtual path so parso does not
        # mutate `script._module_node` in place.
        sub_lines = list(lines)
        sub_lines[line - 1] = lines[line - 1][:receiver_end] + '[]'
        sub_text = '\n'.join(sub_lines)
        try:
            sub_comps = jedi.Script(
                code=sub_text, path='__mse_dict_subscript__.py', project=project
            ).complete(line=line, column=receiver_end + 1, fuzzy=False)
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
        if keys:
            return keys
        try:
            queue = list(script.goto(line=line, column=receiver_end))
        except Exception:
            return keys
        visited = set()
        subscript_keys = []
        while queue:
            definition = queue.pop(0)
            if definition.module_path is not None:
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
                # Walk backward across subscript mutations (e.g. config['k'] = v)
                # so dict subclasses still reach their constructor assignment.
                parent = tree_name.parent
                atom = parent.parent if (parent is not None and parent.type == 'trailer') else parent
                if (atom is not None and atom.type == 'atom_expr'
                        and atom.parent is not None and atom.parent.type == 'expr_stmt'):
                    siblings = atom.parent.children
                    atom_idx = siblings.index(atom)
                    is_lhs = any(
                        child.type == 'operator' and child.value == '='
                        for child in siblings[atom_idx + 1:]
                    )
                    if is_lhs:
                        try:
                            sub_node = ast.parse(
                                atom.get_code(include_prefix=False), mode='eval'
                            ).body
                        except SyntaxError:
                            sub_node = None
                        if (isinstance(sub_node, ast.Subscript)
                                and isinstance(sub_node.value, (ast.Name, ast.Attribute))):
                            try:
                                key = ast.literal_eval(sub_node.slice)
                            except (ValueError, TypeError):
                                key = None
                            if isinstance(key, str):
                                subscript_keys.append(key)
                        try:
                            queue.extend(script.goto(
                                line=definition.line,
                                column=definition.column + len(tree_name.value),
                            ))
                        except Exception:
                            pass
                continue
            stmt_code = stmt.get_code(include_prefix=False)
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
                stmt_lines = stmt_code.splitlines()
                func_line_text = stmt_lines[func.end_lineno - 1]
                # Convert AST UTF-8 byte offset to Unicode character offset for Jedi.
                func_char_col = len(
                    func_line_text.encode('utf-8')[:func.end_col_offset].decode('utf-8')
                )
                func_line = base_line + func.end_lineno - 1
                func_col = (base_col + func_char_col) if func.end_lineno == 1 else func_char_col
                try:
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
            jedi = None
            project = None
            script = None
            if not live and not runtime_only:
                try:
                    jedi = self._get_jedi()
                    if search_paths is not None:
                        project = jedi.Project(os.getcwd(), added_sys_path=search_paths)
                    script = jedi.Script(code=text, project=project)
                    inferred = script.infer(line=line, column=key_call.start())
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
                    jedi, script, lines, line, key_call.start(), project=project)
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
