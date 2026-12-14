"""Family-specific rating in a mixed recommendation pool."""
import math
import unittest
import numpy as np
from travel_agent.recommendation.retriever.hybrid_search import retrieve

class Models:
 def documents(self,texts):return np.ones((len(texts),2))
 def encode(self,texts):return np.ones((len(texts),2))
 def rerank(self,query,texts):return np.zeros(len(texts))

class RatingPolicyTest(unittest.TestCase):
 def test_mixed_pool_only_allowed_families_receive_bonus(self):
  families=[['culture_heritage'],['nature_outdoor'],['food_drink'],['accommodation'],
    ['nightlife'],['shopping_local_life'],['culture_heritage','food_drink'],[]]
  pois=[{'fsq_place_id':str(i),'canonical_name':'place '+str(i),'description':'place',
    'family':f,'rating':[{'source':'Google Maps','score':5,'scale':5,'review_count':1000}]}
    for i,f in enumerate(families)]
  rows=retrieve(pois,'place',8,Models(),tokenize=str.split,return_full_window=True)
  by_id={r['poi']['fsq_place_id']:r['scores'] for r in rows}
  for i in range(8):
   expected=i in (2,3,6)
   self.assertEqual(by_id[str(i)]['rating']['bonus']>0,expected)
   self.assertAlmostEqual(by_id[str(i)]['final'],.5+by_id[str(i)]['rating']['bonus'])
  disabled=retrieve(pois,'place',8,Models(),tokenize=str.split,rating=False)
  self.assertTrue(all(r['scores']['rating']['bonus']==0 for r in disabled))
 def test_candidate_blend_uses_only_enabled_families_for_the_maximum(self):
  pois=[
   {'fsq_place_id':str(i),'canonical_name':'place '+str(i),'description':'place',
    'family':[family],'rating':[{'source':'Google Maps','score':stars,'scale':5,'review_count':count}]}
   for i,(family,stars,count) in enumerate([
    ('food_drink',4.9,99),('accommodation',4.5,9999),
    ('culture_heritage',5,999999),('nightlife',5,99999)])
  ]
  for share in (.2,.3,.4):
   with self.subTest(share=share):
    rows=retrieve(pois,'place',4,Models(),tokenize=str.split,return_full_window=True,
                  rating_families={'food_drink','accommodation'},rating_review_share=share)
    ratings={r['poi']['fsq_place_id']:r['scores']['rating'] for r in rows}
    self.assertAlmostEqual(ratings['0']['bonus'],(1-share)*.98+share*math.log(99)/math.log(9999))
    self.assertAlmostEqual(ratings['1']['bonus'],(1-share)*.9+share)
    self.assertEqual(ratings['0']['candidate_max_review_count'],9999)
    self.assertEqual(ratings['2']['bonus'],0)
    self.assertEqual(ratings['3']['bonus'],0)

if __name__=='__main__':unittest.main()
