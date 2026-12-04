# Laws of the urgent climb on its pure model (urgent-climb.bend): the levels of
# an urgent message from its current holder up to the operator, the holder
# first. From any level the climb reaches the operator in at most the number of
# levels below the operator, the operator keeps the message at every later
# step, and an answer keeps the message at the level that answered.
import Base
import ./urgent-climb.bend as Climb

law the_climb_reaches_the_operator_within_the_remaining_chain:
  for +levels: List<String>
  for +operator: String
  {Climb.climb_steps(Climb.chain(levels,operator),Climb.count(levels)) == Con{operator,Nil{}} : List<String>}

def the_climb_reaches_the_operator_within_the_remaining_chain(levels,operator):
  match levels:
    case Nil{}: {==}
    case level <> rest:
      match rest:
        case Nil{}: {==}
        case next <> higher: the_climb_reaches_the_operator_within_the_remaining_chain(Con{next,higher},operator)

law the_operator_keeps_the_message:
  for +operator: String
  for steps: Nat
  {Climb.climb_steps(Con{operator,Nil{}},steps) == Con{operator,Nil{}} : List<String>}

def the_operator_keeps_the_message(operator,steps):
  match steps:
    case 0n: {==}
    case 1n+rest: the_operator_keeps_the_message(operator,rest)

law an_answer_keeps_the_message_at_its_level:
  for +levels: List<String>
  {Climb.next_holder(levels,True{}) == levels : List<String>}

def an_answer_keeps_the_message_at_its_level(levels):
  {==}

law an_unanswered_message_passes_one_level:
  for +level: String
  for +next: String
  for +higher: List<String>
  {Climb.next_holder(Con{level,Con{next,higher}},False{}) == Con{next,higher} : List<String>}

def an_unanswered_message_passes_one_level(level,next,higher):
  {==}
