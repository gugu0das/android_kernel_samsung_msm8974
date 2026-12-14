"""Compare observable prefixes of existing C8 ARM replays against C7.

Called from check_stop_resume.py --capture. The same linked ARM routines
serve every board selector. The reader sees only complete, persisted lines.
"""
import re

from read_boot6 import MARK
from read_int20c1 import decode, pid1_evidence

TAG = b'E470D1 3.10.84-e470s-dsi-boot6 id=00000005 I20C8_BUILD rc=0\n'


def visible(raw):
    marks = [MARK.fullmatch(row) for row in raw.splitlines() if row]
    assert all(marks)
    return [(m[2].decode(), int(m[3])) for m in marks]


def last(raw):
    # Even a reused session id cannot borrow a later boot's progress.
    data = TAG + raw + b'\nsbl1_ddr_init\n' + TAG + TAG.replace(b'I20C8_BUILD', b'S6_MM_IN')
    rows = list(decode(data, first=True, c8=True))
    assert rows[-1] == 'Last recorded event  '+rows[-2]
    return rows[-2].split(maxsplit=1)[1]


def evidence(raw):
    return pid1_evidence(decode(TAG + raw + b'\nsbl1_ddr_init\n' + TAG +
                                TAG.replace(b'I20C8_BUILD', b'S6_MM_IN'),
                                first=True, c8=True))


def compare(samples, field):
    for name, event, cpu in (('credit', ('S8_CREDIT', 0), 2),
                             ('queued', ('S8_WAKE', 1), 0)):
        prefix, whole, lost = samples[name]
        assert not lost and len(prefix) < len(whole)
        before = visible(prefix)
        assert before[-5:] == [('S8_CB_RET', 0), ('S8_SIG_IN', 0),
                               ('S8_COMPLETE', 0), event, ('S8_SIG_OUT', 0)]
        projected = [(k, v) for k, v in before if not k.startswith('S8_')]
        assert projected == field[:3]+[('S6_WORK_OUT', cpu)]
        assert (projected == field) == (name == 'credit')
        assert last(prefix) == last(whole[:len(prefix)]) == 'S8_SIG_OUT rc=0'
        assert last(whole) == 'E5_MM_RET rc=0'
        assert 'unconfirmed' in evidence(prefix)
        assert 'MM path observed' in evidence(whole)
        # Cut after every persisted line. Also ignore incomplete next records.
        milestones = ['S8_CB_RET rc=0', 'S8_SIG_IN rc=0', 'S8_COMPLETE rc=0',
                      '%s wake_accepted=%d' % event, 'S8_SIG_OUT rc=0',
                      'S8_SWITCH observed_cpu=2', 'S8_WAIT_OUT observed_cpu=2',
                      'S6_STOP_RET rc=0', 'S6_SCHED_OUT observed_cpu=2', 'S6_MM_IN rc=0']
        lines = list(re.finditer(rb'E470D1 [^\n]+\n', whole))
        pos = next(i for i, m in enumerate(lines) if b' S8_CB_RET ' in m[0])
        for i, expected in enumerate(milestones, pos):
            end = whole[:lines[i].end()]
            partial = whole[:lines[i+1].start()+18]
            assert last(end) == expected and last(partial) == expected, expected
            verdict = ('MM path observed' if i == pos+9 else
                       'caller return observed' if i >= pos+6 else 'unconfirmed')
            assert verdict in evidence(end) and verdict in evidence(partial)
        print('OBS', name, 'pre-resume == truncated success, last SIG_OUT,',
              'C7 projection', projected == field, 'cuts', len(milestones)*2)

    _, gap, count = samples['one_gap']
    logged = visible(gap)
    assert count == 1 and ('S8_CB_RET', 0) not in logged
    assert ('S8_GAP', 1) in logged and ('S6_LOG_LOST', 1) in logged
    assert ('S6_MM_IN', 0) in logged
    assert last(gap) == 'S6_LOG_LOST lost_samples=1'
    assert 'S8_GAP=1 S6_LOG_LOST=1' in evidence(gap)
    prefix, whole, count = samples['lost_tail']
    assert prefix == whole and count > 0
    assert [(k, v) for k, v in visible(whole) if not k.startswith('S8_')] == field
    assert last(whole) == 'S6_WORK_OUT observed_cpu=2'
    assert 'unconfirmed' in evidence(whole)
    # Loss of the rest of the ring and truncation give identical bytes.
    ideal = samples['credit'][1]
    assert ideal.startswith(whole) and len(ideal) > len(whole)
    print('OBS gap=1 reported twice, same loss. Entire tail lost', count,
          'in model, no loss record, C7 projection matches.')
