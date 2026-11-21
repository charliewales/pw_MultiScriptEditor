import os
import sys
import time
import traceback
from threading import Event, Lock, Thread, get_ident

from vendor.Qt.QtCore import QCoreApplication, QObject, Signal


class ExecutionStopped(BaseException):
    """Stop one execution without being swallowed by ordinary exception handlers."""

    def __init__(self, execution=None):
        super().__init__()
        self.execution = execution


class StdoutProxy:
    def __init__(self, write_func):
        self.write_func = write_func
        self.skip = False

    def write(self, text):
        if not self.skip:
            stripped_text = text.rstrip('\n')
            self.write_func(stripped_text)
        self.skip = not self.skip

    def flush(self):
        pass


class ExecutionManager(QObject):
    active_count_changed = Signal(int)

    def __init__(self):
        super().__init__()
        self._executions = []

    def request_stop(self):
        if self._executions:
            self._executions[-1]['stop'] = True

    def run_command(self, command, namespace, output_callback, close_callback):
        """
        Executes a python command within the given namespace.
        Output is redirected to output_callback.
        If a SystemExit is raised, close_callback is called.
        """
        if not command:
            return

        execution = {'stop': False}
        frames = set()
        inherited_traces = {}
        ticks = 0
        next_events = 0
        editor_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__))) + os.sep
        monitoring = getattr(sys, 'monitoring', None)
        tool_id = None
        pulse_done = Event()
        pulse_thread = None
        owner_thread = get_ident()
        execution_code = None
        armed_code = None
        arm_lock = Lock()
        unwinding = set()

        def arm(code):
            nonlocal armed_code
            with arm_lock:
                if armed_code is not None:
                    monitoring.set_local_events(tool_id, armed_code, 0)
                armed_code = code
                if code is not None:
                    monitoring.set_local_events(tool_id, code, monitoring.events.LINE | monitoring.events.JUMP)

        def stop(frame):
            if execution['stop']:
                while frame is not None:
                    unwinding.add(frame)
                    if frame.f_code is execution_code:
                        break
                    frame = frame.f_back
                raise ExecutionStopped(execution)

        def qt_exception(error_type, error, tb):
            if isinstance(error, ExecutionStopped) and error.execution is execution:
                # Qt swallowed the control exception; retry after its callback unwinds.
                unwinding.clear()
                if tool_id is None:
                    sys.settrace(trace)
                else:
                    arm(execution_code)
                return
            previous_excepthook(error_type, error, tb)

        def monitor(code, *args):
            if get_ident() != owner_thread:
                return
            frame = sys._getframe(1)
            if code.co_filename.startswith(editor_root):
                return
            while frame is not None and frame.f_globals is not namespace:
                frame = frame.f_back
            if frame is None:
                return
            arm(None)
            if self._executions[-1] is not execution:
                return
            frame = sys._getframe(1)
            ancestor = frame
            while ancestor is not None:
                if ancestor in unwinding:
                    return
                ancestor = ancestor.f_back
            QCoreApplication.processEvents()
            stop(frame)

        def pulse():
            while not pulse_done.wait(.03):
                if self._executions[-1] is execution:
                    frame = sys._current_frames().get(owner_thread)
                    target = frame
                    while frame is not None:
                        if frame in unwinding:
                            break
                        if frame.f_code is execution_code:
                            arm(target.f_code)
                            break
                        frame = frame.f_back
                    del frame, target

        def trace(frame, event, arg):
            nonlocal ticks, next_events
            if previous_trace is not None:
                inherited = previous_trace if event == 'call' else inherited_traces.get(frame)
                if inherited is not None:
                    following = inherited(frame, event, arg)
                    if event == 'return' or following is None:
                        inherited_traces.pop(frame, None)
                    else:
                        inherited_traces[frame] = following
            if event == 'call':
                if frame.f_code.co_filename.startswith(editor_root):
                    return trace if frame in inherited_traces else None
                if frame.f_globals is not namespace and frame.f_back not in frames:
                    return trace if frame in inherited_traces else None
                frames.add(frame)
            if frame not in frames:
                return trace if frame in inherited_traces else None
            if event == 'line' and self._executions[-1] is execution:
                if execution['stop']:
                    stop(frame)
                ticks += 1
                if ticks == 1 or ticks % 256 == 0:
                    if time.monotonic() >= next_events:
                        QCoreApplication.processEvents()
                        next_events = time.monotonic() + .03
                    if execution['stop']:
                        stop(frame)
            elif event == 'return':
                frames.discard(frame)
            return trace

        def execute():
            nonlocal execution_code
            try:
                code = compile(command, '<string>', 'eval')
            except SyntaxError:
                code = None
            if code is None:
                code = compile(command, '<string>', 'exec')
            execution_code = code
            if tool_id is not None:
                arm(code)
            result = eval(code, namespace, namespace)
            if result is not None:
                output_callback(repr(result))

        tmp_stdout = sys.stdout
        previous_trace = sys.gettrace()
        previous_excepthook = sys.excepthook
        self._executions.append(execution)
        self.active_count_changed.emit(len(self._executions))
        sys.stdout = StdoutProxy(output_callback)

        try:
            sys.excepthook = qt_exception
            if monitoring is not None:
                for candidate in range(5, -1, -1):
                    try:
                        monitoring.use_tool_id(candidate, 'Multi Script Editor Stop')
                    except ValueError:
                        continue
                    tool_id = candidate
                    break
            if tool_id is None:
                # shortcut: older Python or occupied monitoring IDs use tracing; upgrade to Python 3.12+.
                sys.settrace(trace)
            else:
                monitoring.register_callback(tool_id, monitoring.events.LINE, monitor)
                monitoring.register_callback(tool_id, monitoring.events.JUMP, monitor)
                pulse_thread = Thread(target=pulse, name='MSE Stop pulse', daemon=True)
                pulse_thread.start()
            # Nested runs can start inside the trace callback's Qt event processing.
            sys.call_tracing(execute, ())
            if execution['stop']:
                raise ExecutionStopped(execution)
        except SystemExit:
            close_callback()
        except Exception as error:
            error_traceback = error.__traceback__
            while error_traceback is not None and error_traceback.tb_frame.f_code.co_filename == __file__:
                error_traceback = error_traceback.tb_next
            output_callback(''.join(traceback.format_exception(type(error), error, error_traceback)).rstrip())
            return False
        finally:
            if tool_id is not None:
                pulse_done.set()
                if pulse_thread is not None:
                    pulse_thread.join()
                arm(None)
                monitoring.register_callback(tool_id, monitoring.events.LINE, None)
                monitoring.register_callback(tool_id, monitoring.events.JUMP, None)
                monitoring.free_tool_id(tool_id)
            sys.settrace(previous_trace)
            if sys.excepthook is qt_exception:
                sys.excepthook = previous_excepthook
            sys.stdout = tmp_stdout
            frames.clear()
            inherited_traces.clear()
            unwinding.clear()
            self._executions.pop()
            self.active_count_changed.emit(len(self._executions))
        return True
