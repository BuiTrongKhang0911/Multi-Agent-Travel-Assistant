# Rating policy

Recommendation adds rating only for POIs whose family includes food_drink,
or accommodation. A POI with several families qualifies if either one
matches. This is evaluated per POI, including mixed pools; other POIs keep their
rating data for display but receive zero ranking bonus.

The shared retrieve function defaults to this family policy. rating=False
disables all rating bonuses. rating_families=None is an explicit unrestricted
override; normal recommendation passes RATING_FAMILIES explicitly.

Planning computes its own POI quality in `planning/kb/store.py` for candidate
selection and the solver objective.
