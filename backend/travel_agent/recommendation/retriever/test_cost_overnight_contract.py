import unittest
from datetime import datetime
from pydantic import ValidationError
from travel_agent.recommendation.planner.family_selector import CostFilter, TimeFilter
from travel_agent.recommendation.retriever.constraints import cost_bounds, check_cost, check_time


class CostOvernightContract(unittest.TestCase):
    def test_single_amount_and_free(self):
        for value,cap in [(0,0),(100000,200000),(200000,300000),(500000,650000),(3000000,3300000)]:
            c=CostFilter(type='entrance',exact_amount=value)
            self.assertEqual(cost_bounds(c),(0,cap))
            self.assertEqual(c.exact_amount,value)
        free=CostFilter(type='entrance',exact_amount=0)
        self.assertEqual(check_cost({'costs':[dict(type='entrance',currency_code='VND',amount=1)]},free),'fail')
        self.assertEqual(check_cost({'costs':[dict(type='entrance',currency_code='VND',amount=0)]},free),'pass')

    def test_range_lower_is_never_expanded(self):
        c=CostFilter(type='room',min_amount=500000,max_amount=1000000)
        self.assertEqual(cost_bounds(c),(500000,1300000))
        self.assertEqual(cost_bounds(CostFilter(type='room',min_amount=500000)), (500000, float('inf')))

    def test_invalid_mixed_or_empty_cost(self):
        for fields in [dict(exact_amount=0,max_amount=0),dict(exact_amount=300000,min_amount=0),dict(),dict(min_amount=2,max_amount=1)]:
            with self.assertRaises(ValidationError):CostFilter(type='entrance',**fields)

    def test_continuous_friday_to_saturday(self):
        c=TimeFilter(mode='time_range',day_of_week='friday',start_time='21:00',end_time='00:30')
        def period(day,start,end):return dict(day_of_week=day,opens_at=start,closes_at=end)
        def verdict(spans):return check_time({'opening_hours':{'weekly_periods':spans}},c,datetime(2026,10,26))
        self.assertEqual(verdict([period('friday','18:00','01:00')]),'pass')
        self.assertEqual(verdict([period('friday','18:00','24:00'),period('saturday','00:00','02:00')]),'pass')
        self.assertEqual(verdict([period('friday','18:00','24:00'),period('saturday','00:15','02:00')]),'fail')
        self.assertEqual(verdict([period('friday','18:00','23:30'),period('saturday','00:00','02:00')]),'fail')
        self.assertEqual(verdict([period('friday','00:00','02:00')]),'fail')

    def test_sunday_wraps_into_monday(self):
        c=TimeFilter(mode='time_range',day_of_week='sunday',start_time='23:00',end_time='00:30')
        p={'opening_hours':{'weekly_periods':[dict(day_of_week='sunday',opens_at='22:00',closes_at='24:00'),dict(day_of_week='monday',opens_at='00:00',closes_at='01:00')]}}
        self.assertEqual(check_time(p,c,datetime(2026,10,26)),'pass')

if __name__=='__main__':unittest.main()
