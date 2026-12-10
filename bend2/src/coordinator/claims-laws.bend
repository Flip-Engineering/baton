# CLAIM: the state of a Player's sampling inspection plan follows CSP-1 (Dodge
# 1943). The transition is a pure function from a state and one verification
# result to a state. A claim that holds in the every-claim state raises the
# count; the hold that brings the count to the clearance number I enters
# sampling; a claim that fails in either state returns to the every-claim state
# with count zero; a claim that holds in sampling keeps sampling. From the start
# of a plan, I holds in a row enter sampling. The inspection read reports the
# fold of this transition over the recorded outcomes; bend2/test/claims.py
# compares it with an independent fold.
import Base
import ./claims.bend as Claims
import ./knowledge.bend as Knowledge

law a_plan_starts_in_the_every_claim_state_with_count_zero:
  for +i: Nat
  {Claims.start(i) == Claims.Every{0n,i} : Claims.Phase}

def a_plan_starts_in_the_every_claim_state_with_count_zero(i):
  {==}

law a_hold_in_the_every_claim_state_raises_the_count:
  for +i: Nat
  for +held: Nat
  for +left: Nat
  {Claims.step(i,Claims.Every{held,2n+left},Claims.Holds{}) == Claims.Every{1n+held,1n+left} : Claims.Phase}

def a_hold_in_the_every_claim_state_raises_the_count(i,held,left):
  {==}

law the_hold_that_reaches_the_clearance_number_enters_sampling:
  for +i: Nat
  for +held: Nat
  {Claims.step(i,Claims.Every{held,1n},Claims.Holds{}) == Claims.Sampling{} : Claims.Phase}

def the_hold_that_reaches_the_clearance_number_enters_sampling(i,held):
  {==}

law a_failure_in_the_every_claim_state_returns_to_count_zero:
  for +i: Nat
  for +held: Nat
  for +left: Nat
  {Claims.step(i,Claims.Every{held,left},Claims.Fails{}) == Claims.Every{0n,i} : Claims.Phase}

def a_failure_in_the_every_claim_state_returns_to_count_zero(i,held,left):
  {==}

law a_failure_in_sampling_returns_to_the_every_claim_state:
  for +i: Nat
  {Claims.step(i,Claims.Sampling{},Claims.Fails{}) == Claims.Every{0n,i} : Claims.Phase}

def a_failure_in_sampling_returns_to_the_every_claim_state(i):
  {==}

law a_hold_in_sampling_keeps_sampling:
  for +i: Nat
  {Claims.step(i,Claims.Sampling{},Claims.Holds{}) == Claims.Sampling{} : Claims.Phase}

def a_hold_in_sampling_keeps_sampling(i):
  {==}

def holds(n: Nat) -> List<Claims.Check>:
  match n:
    case 0n: Nil{}
    case 1n+rest: Con{Claims.Holds{},holds(rest)}

law the_remaining_holds_enter_sampling:
  for +i: Nat
  for +left: Nat
  for +held: Nat
  {Claims.fold(i,holds(1n+left),Claims.Every{held,1n+left}) == Claims.Sampling{} : Claims.Phase}

def the_remaining_holds_enter_sampling(i,left,held):
  match left:
    case 0n:
      {==}
    case 1n+rest:
      the_remaining_holds_enter_sampling(i,rest,1n+held)

law clearance_holds_from_the_start_enter_sampling:
  for +k: Nat
  {Claims.fold(1n+k,holds(1n+k),Claims.start(1n+k)) == Claims.Sampling{} : Claims.Phase}

def clearance_holds_from_the_start_enter_sampling(k):
  the_remaining_holds_enter_sampling(1n+k,k,0n)

law a_failure_after_any_history_returns_to_count_zero:
  for +i: Nat
  for +phase: Claims.Phase
  {Claims.fold(i,[Claims.Fails{}],phase) == Claims.Every{0n,i} : Claims.Phase}

def a_failure_after_any_history_returns_to_count_zero(i,phase):
  {==}

# The practice record of a knowledge read counts the same verification as the
# claims package: knowledge.bend cannot import claims.bend, so it states the
# definition again, and this law keeps the two definitions one.
law the_knowledge_read_counts_the_verification_that_claims_counts:
  for +v: String
  {Claims.counts(v) == Knowledge.verification_counts(v) : String}

def the_knowledge_read_counts_the_verification_that_claims_counts(v):
  {==}
