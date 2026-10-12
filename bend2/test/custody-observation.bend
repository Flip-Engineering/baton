import Base
import ../../src/coordinator/custody-observation.bend as Custody

# Fixture for the passive custody presentation decisions (issue #712). The
# host probe reports evidence only; these checks pin the pure decision for
# every evidence shape the host emits. The module defines no laws; this
# fixture runs as an ordinary Bend program under the admitted runner.

def check(name: String, ok: Bool) -> IO(Unit):
  match ok:
    case True{}: IO.print(name ++ "-ok\n")
    case False{}: IO.die(Unit,1,name ++ "-failed\n")

def kept(name: String, presentation: Custody.Presentation) -> IO(Unit):
  match presentation:
    case Custody.KeepRecorded{}: check(name,True{})
    case other: check(name,False{})

def ended_as(name: String, presentation: Custody.Presentation, expected: String) -> IO(Unit):
  match presentation:
    case Custody.PresentEnded{+outcome}: check(name,String.eq(outcome,expected))
    case other: check(name,False{})

def uncertain_with(name: String, presentation: Custody.Presentation, expected: String) -> IO(Unit):
  match presentation:
    case Custody.PresentUncertain{+reason}: check(name,String.eq(reason,expected))
    case other: check(name,False{})

def checks() -> IO(Unit):
  do IO<Unit>:
    alive : Unit <- kept("surviving-native-keeps-recorded-row",Custody.decide(Custody.parse("native=alive;status=;keeper=absent;reason=")))
    alivekeeper : Unit <- kept("live-native-with-keeper-keeps-recorded-row",Custody.decide(Custody.parse("native=alive;status=;keeper=present;reason=")))
    exited : Unit <- ended_as("ended-native-presents-exit-status",Custody.decide(Custody.parse("native=ended;status=exit 13;keeper=unknown;reason=")),"exit 13")
    malformed : Unit <- uncertain_with("malformed-retained-status-stays-uncertain",Custody.decide(Custody.parse("native=uncertain;status=;keeper=unknown;reason=retained status malformed")),"custody uncertain: retained status malformed")
    retained : Unit <- ended_as("ended-native-presents-retained-signal",Custody.decide(Custody.parse("native=ended;status=signal 15;keeper=unknown;reason=")),"signal 15")
    noretained : Unit <- ended_as("ended-native-without-status-and-keeper-stays-unknown",Custody.decide(Custody.parse("native=ended;status=;keeper=absent;reason=exit status not retained")),"unknown (native ended; exit status not retained)")
    ownerheld : Unit <- uncertain_with("ended-native-under-observing-owner-awaits-settlement",CustodyObs.decide_with_owner(CustodyObs.parse("native=ended;status=;keeper=unknown;reason=exit status not retained"),True{}),"native ended, owner retains custody")
    keeperheld : Unit <- uncertain_with("ended-native-under-live-keeper-awaits-settlement",Custody.decide(Custody.parse("native=ended;status=;keeper=present;reason=exit status not retained")),"native ended; keeper custody possible")
    gonedir : Unit <- uncertain_with("absent-directory-stays-uncertain",Custody.decide(Custody.parse("native=uncertain;status=;keeper=absent;reason=retained directory absent, native generation unobserved")),"custody uncertain: retained directory absent, native generation unobserved")
    starting : Unit <- uncertain_with("starting-before-birth-stays-uncertain",Custody.decide(Custody.parse("native=uncertain;status=;keeper=unknown;reason=starting before birth")),"custody uncertain: starting before birth")
    unreadable : Unit <- uncertain_with("unreadable-birth-stays-uncertain",Custody.decide(Custody.parse("native=uncertain;status=;keeper=unknown;reason=native birth unreadable")),"custody uncertain: native birth unreadable")
    failed : Unit <- uncertain_with("failed-probe-stays-uncertain",Custody.decide(Custody.parse(Custody.probe_failed((13,"Permission denied")))),"custody uncertain: observation failed: 13 Permission denied")
    equaled : Unit <- uncertain_with("reason-with-equals-keeps-text",Custody.decide(Custody.parse("native=uncertain;status=;keeper=unknown;reason=observation failed: 5 Input/output error=x")),"custody uncertain: observation failed: 5 Input/output error=x")
    IO.print("custody-observation-ok\n")

def main() -> IO(Unit):
  do IO<Unit>:
    ran : Unit <- checks()
    IO.print("custody-observation-done\n")
