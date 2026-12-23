The frozen phase 0 skeleton of Oath and Ivory (#63): the state model every
slice must match. `nanorpg --check --against tests/contracts/ivory` compares
each region of the live story with its stub here; a finished venture must
have exactly the outcomes its stub promised (#56). Change it only on purpose,
as a contract change, never as a side effect of writing a slice.
