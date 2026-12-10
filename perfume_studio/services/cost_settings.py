from dataclasses import dataclass


def setting_number(db,key,default=0):
    rows=db.query('SELECT value FROM app_meta WHERE key=?',(key,))
    try:return max(0,float(rows[0]['value'])) if rows else default
    except (ValueError,TypeError):return default


@dataclass
class BatchCost:
    base:float
    pipettes:float
    bottle:float

    @property
    def total(self):return round(self.base+self.pipettes+self.bottle,2)


def batch_cost(base,ingredient_count,enabled=False,pipette_price=0,bottle_price=0):
    return BatchCost(float(base),round(max(0,ingredient_count)*max(0,pipette_price),2) if enabled else 0,
                     round(max(0,bottle_price),2) if enabled else 0)
