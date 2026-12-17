# One step of a mission: drive to `station`, then perform `action` there.
string station
string action        # goto | pick | drop | charge
string item          # SKU for pick/drop (empty otherwise)
string robot         # fleet: robot namespace that performs the step (empty = manager chooses)
