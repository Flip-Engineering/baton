import Base
import ../../src/coordinator/custody-observation.bend as Custody

# Fixture for the passive custody presentation decisions (issue #712). The
# host probe supplies native evidence and the typed owner query supplies
# custody evidence; these checks pin the composed decision for every
# evidence shape. The module defines no laws; this fixture runs as an
# ordinary Bend program under the admitted runner.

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

def decode_known_result(state: String) -> Bool:
  match Custody.decode_owner(state):
    case Custody.OwnerKnown{+observing}: observing
    case other: False{}

def decode_absent_result(state: String) -> Bool:
  match Custody.decode_owner(state):
    case Custody.OwnerAbsent{}: True{}
    case other: False{}

def decode_malformed_result(state: String) -> Bool:
  match Custody.decode_owner(state):
    case Custody.OwnerMalformed{}: True{}
    case other: False{}

def decode_other_result(state: String) -> Bool:
  match Custody.decode_owner(state):
    case Custody.OwnerQueryFailed{+reason}: Bool.not(String.eq(reason,""))
    case other: False{}

def decode_failed_result(state: String) -> Bool:
  match Custody.decode_owner(state):
    case Custody.OwnerQueryFailed{+reason}: String.eq(reason,"owner query returned no state")
    case other: False{}

def checks() -> IO(Unit):
  do IO<Unit>:
    alive : Unit <- kept("surviving-native-keeps-recorded-row",Custody.decide(Custody.parse("native=alive;status=;keeper=absent;reason="),Custody.OwnerAbsent{}))
    aliveowner : Unit <- kept("live-native-under-known-owner-keeps-recorded-row",Custody.decide(Custody.parse("native=alive;status=;keeper=file-present;reason="),Custody.OwnerKnown{True{}}))
    exited : Unit <- ended_as("ended-native-presents-exit-status",Custody.decide(Custody.parse("native=ended;status=exit 13;keeper=unknown;reason="),Custody.OwnerAbsent{}),"exit 13")
    signalled : Unit <- ended_as("ended-native-presents-retained-signal",Custody.decide(Custody.parse("native=ended;status=signal 15;keeper=unknown;reason="),Custody.OwnerMalformed{}),"signal 15")
    noretained : Unit <- ended_as("ended-native-without-status-and-owner-stays-unknown",Custody.decide(Custody.parse("native=ended;status=;keeper=unknown;reason=exit status not retained"),Custody.OwnerAbsent{}),"unknown (native ended; exit status not retained)")
    ownerheld : Unit <- uncertain_with("ended-native-under-observing-owner-awaits-settlement",Custody.decide(Custody.parse("native=ended;status=;keeper=unknown;reason=exit status not retained"),Custody.OwnerKnown{True{}}),"native ended, owner retains custody")
    ownernoobserver : Unit <- uncertain_with("ended-native-under-owner-without-observer-stays-uncertain",Custody.decide(Custody.parse("native=ended;status=;keeper=unknown;reason=exit status not retained"),Custody.OwnerKnown{False{}}),"native ended, owner present without observer")
    keeperheld : Unit <- uncertain_with("ended-native-beside-control-file-awaits-settlement",Custody.decide(Custody.parse("native=ended;status=;keeper=file-present;reason=exit status not retained"),Custody.OwnerAbsent{}),"native ended; keeper custody possible")
    malformedowner : Unit <- uncertain_with("malformed-owner-metadata-stays-uncertain",Custody.decide(Custody.parse("native=ended;status=;keeper=unknown;reason=exit status not retained"),Custody.OwnerMalformed{}),"custody uncertain: owner metadata malformed")
    failedowner : Unit <- uncertain_with("failed-owner-query-stays-uncertain",Custody.decide(Custody.parse("native=ended;status=;keeper=unknown;reason=exit status not retained"),Custody.OwnerQueryFailed{"query refused"}),"custody uncertain: query refused")
    gonedir : Unit <- uncertain_with("absent-directory-stays-uncertain",Custody.decide(Custody.parse("native=uncertain;status=;keeper=absent;reason=retained directory absent, native generation unobserved"),Custody.OwnerAbsent{}),"custody uncertain: retained directory absent, native generation unobserved")
    starting : Unit <- uncertain_with("starting-before-birth-stays-uncertain",Custody.decide(Custody.parse("native=uncertain;status=;keeper=unknown;reason=starting before birth"),Custody.OwnerAbsent{}),"custody uncertain: starting before birth")
    unreadable : Unit <- uncertain_with("unreadable-birth-stays-uncertain",Custody.decide(Custody.parse("native=uncertain;status=;keeper=unknown;reason=native birth unreadable"),Custody.OwnerAbsent{}),"custody uncertain: native birth unreadable")
    malformedstatus : Unit <- uncertain_with("malformed-retained-status-stays-uncertain",Custody.decide(Custody.parse("native=uncertain;status=;keeper=unknown;reason=retained status malformed"),Custody.OwnerAbsent{}),"custody uncertain: retained status malformed")
    failed : Unit <- uncertain_with("failed-probe-stays-uncertain",Custody.decide(Custody.parse(Custody.probe_failed((13,"Permission denied"))),Custody.OwnerAbsent{}),"custody uncertain: observation failed: 13 Permission denied")
    equaled : Unit <- uncertain_with("reason-with-equals-keeps-text",Custody.decide(Custody.parse("native=uncertain;status=;keeper=unknown;reason=observation failed: 5 Input/output error=x"),Custody.OwnerAbsent{}),"custody uncertain: observation failed: 5 Input/output error=x")
    decodedknown : Unit <- check("decode-owner-production-shaped-known",decode_known_result("{\"attempt\":7,\"generation\":2,\"spool_bytes\":0,\"checkpoint_offset\":0,\"checkpoint_verified\":false,\"status\":0,\"status_known\":false,\"observing\":true,\"owner_known\":true,\"owner_query\":\"known\",\"database_dev\":16777234,\"database_ino\":998877}"))
    decodedabsent : Unit <- check("decode-owner-absent",decode_absent_result("{\"owner_query\":\"absent\"}"))
    decodedmalformed : Unit <- check("decode-owner-malformed",decode_malformed_result("{\"owner_query\":\"malformed\"}"))
    decodedempty : Unit <- check("decode-owner-empty-fails-typed",decode_failed_result(""))
    decodedmalformedvalue : Unit <- check("decode-owner-malformed-query-value",decode_other_result("{\"owner_query\":42}"))
    decodedduplicate : Unit <- check("decode-owner-duplicate-key-takes-first",decode_absent_result("{\"owner_query\":\"absent\",\"owner_query\":\"known\"}"))
    decodedbadbool : Unit <- check("decode-owner-unquoted-owner-known-is-known-not-observing",match Custody.decode_owner("{\"owner_known\":true,\"observing\":maybe,\"owner_query\":\"known\"}"):
      case Custody.OwnerKnown{+observing}: Bool.not(observing)
      case other: False{})
    decodedquoted : Unit <- check("decode-owner-quoted-escape-value-reports-typed",decode_other_result("{\"owner_query\":\"abs\"ent\"}"))
    IO.print("custody-observation-ok\n")

def main() -> IO(Unit):
  do IO<Unit>:
    ran : Unit <- checks()
    IO.print("custody-observation-done\n")
