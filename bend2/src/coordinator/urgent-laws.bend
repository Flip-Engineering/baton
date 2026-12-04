# Laws of the urgent climb on its pure model (urgent-climb.bend): the levels of
# an urgent message from its current holder up to the operator, the holder
# first. From any level the climb reaches the operator in at most the number of
# levels below the operator, the operator keeps the message at every later
# step, and an answer keeps the message at the level that answered.
import Base
import ./urgent-climb.bend as Climb

# A holder with the given levels above it, below the operator, passes the
# message to the operator in one step more than the number of those levels.
law a_holder_reaches_the_operator_after_the_levels_above_it:
  for +above: List<&2,String>
  for +holder: String
  for +operator: String
  {Climb.climb_steps(1n+Climb.count(above),Con{holder,Climb.chain(above,operator)}) == Con{operator,Nil{}} : List<&2,String>}

def a_holder_reaches_the_operator_after_the_levels_above_it(above,holder,operator):
  match above:
    case Nil{}: {==}
    case next <> higher: a_holder_reaches_the_operator_after_the_levels_above_it(higher,next,operator)

law the_climb_reaches_the_operator_within_the_remaining_chain:
  for +levels: List<&2,String>
  for +operator: String
  {Climb.climb_steps(Climb.count(levels),Climb.chain(levels,operator)) == Con{operator,Nil{}} : List<&2,String>}

def the_climb_reaches_the_operator_within_the_remaining_chain(levels,operator):
  match levels:
    case Nil{}: {==}
    case holder <> above: a_holder_reaches_the_operator_after_the_levels_above_it(above,holder,operator)

law the_operator_keeps_the_message:
  for steps: Nat
  for +operator: String
  {Climb.climb_steps(steps,Con{operator,Nil{}}) == Con{operator,Nil{}} : List<&2,String>}

def the_operator_keeps_the_message(steps,operator):
  match steps:
    case 0n: {==}
    case 1n+rest: the_operator_keeps_the_message(rest,operator)

law an_answer_keeps_the_message_at_its_level:
  for +levels: List<&2,String>
  {Climb.next_holder(levels,True{}) == levels : List<&2,String>}

def an_answer_keeps_the_message_at_its_level(levels):
  {==}

law an_unanswered_message_passes_one_level:
  for +level: String
  for +next: String
  for +higher: List<&2,String>
  {Climb.next_holder(Con{level,Con{next,higher}},False{}) == Con{next,higher} : List<&2,String>}

def an_unanswered_message_passes_one_level(level,next,higher):
  {==}
