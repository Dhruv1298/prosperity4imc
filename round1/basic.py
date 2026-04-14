from datamodel import OrderDepth, UserId, TradingState, Order
from typing import List

class Trader:
    def run(self, state: TradingState):
        result = {}
        
        # We only care about this one asset for now
        product = 'INTARIAN_PEPPER_ROOT'
        
        if product in state.order_depths:
            order_depth: OrderDepth = state.order_depths[product]
            orders: List[Order] = []
            
            # Check how much inventory we currently have
            current_position = state.position.get(product, 0)
            
            # Make sure the market actually has data
            if len(order_depth.sell_orders) != 0 and len(order_depth.buy_orders) != 0:
                
                # Find the best prices currently available
                best_ask = min(order_depth.sell_orders.keys())
                best_bid = max(order_depth.buy_orders.keys())
                
                # Calculate the simplest possible "Fair Price"
                mid_price = (best_ask + best_bid) / 2
                
                # Decide our prices: Buy 2 units cheaper than fair, Sell 2 units higher
                our_buy_price = int(mid_price - 2)
                our_sell_price = int(mid_price + 2)
                
                # Only buy if we have less than 10 units (prevent hoarding)
                if current_position < 10:
                    orders.append(Order(product, our_buy_price, 1)) # Buy 1 unit
                    
                # Only sell if we have more than -10 units (prevent massive shorting)
                if current_position > -10:
                    orders.append(Order(product, our_sell_price, -1)) # Sell 1 unit
                    
            result[product] = orders
            
        # Required return variables
        return result, 1, ""