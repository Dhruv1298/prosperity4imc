import json
from datamodel import OrderDepth, UserId, TradingState, Order
from typing import List, Dict

class Trader:
    def run(self, state: TradingState):
        # The engine expects a dictionary of your orders back
        result = {}
        
        # 1. UNPACK MEMORY
        # Load our previous EMA calculations from the last tick
        trader_state = {}
        if state.traderData != "":
            try:
                trader_state = json.loads(state.traderData)
            except Exception:
                pass 

        # We are focusing on INTARIAN_PEPPER_ROOT for now
        product = 'INTARIAN_PEPPER_ROOT'
        position_limit = 20 # The hard position limit set by the exchange
        
        if product in state.order_depths:
            order_depth: OrderDepth = state.order_depths[product]
            orders: List[Order] = []
            
            # 2. CHECK INVENTORY
            # Default to 0 if we don't hold anything yet
            current_position = state.position.get(product, 0)
            
            # Ensure the market actually has liquidity before we do math
            if len(order_depth.sell_orders) != 0 and len(order_depth.buy_orders) != 0:
                
                # 3. READ THE MARKET
                best_ask = min(order_depth.sell_orders.keys())
                best_bid = max(order_depth.buy_orders.keys())
                mid_price = (best_ask + best_bid) / 2
                
                # 4. CALCULATE FAIR PRICE (EMA)
                alpha = 0.2 # Smoothing factor (tweak this based on your EDA!)
                
                if product not in trader_state:
                    # First tick: Initialize EMA with current mid-price
                    current_ema = mid_price
                else:
                    # Subsequent ticks: Update EMA based on history
                    previous_ema = trader_state[product]
                    current_ema = (mid_price * alpha) + (previous_ema * (1 - alpha))
                
                # Save the new EMA back to memory for the next tick
                trader_state[product] = current_ema
                
                # 5. INVENTORY MANAGEMENT (THE SKEW)
                # If we have too much inventory, we lower prices to encourage selling
                # If we are short, we raise prices to encourage buying
                risk_factor = 0.5 
                skew = current_position * risk_factor
                
                # 6. SET OUR QUOTES
                # We want a base spread of 2 (1 tick below/above fair price)
                # Then we apply our inventory skew to shift our anchor
                our_bid_price = int(round(current_ema - 1 - skew))
                our_ask_price = int(round(current_ema + 1 - skew))
                
                # 7. EXECUTE ORDERS WITH SAFETY LIMITS
                # Calculate how much we can actually buy/sell without hitting the limit of 20
                max_buy_qty = position_limit - current_position
                max_sell_qty = -position_limit - current_position # Negative value for sells
                
                # Place Buy Order if we have room
                if max_buy_qty > 0:
                    # Quoting a small, safe quantity of 2 to test the waters
                    safe_buy_volume = min(2, max_buy_qty)
                    orders.append(Order(product, our_bid_price, safe_buy_volume))
                    
                # Place Sell Order if we have room
                if max_sell_qty < 0:
                    # Remember sell volumes must be negative
                    safe_sell_volume = max(-2, max_sell_qty) 
                    orders.append(Order(product, our_ask_price, safe_sell_volume))
                    
            # Attach orders to the final result dictionary
            result[product] = orders
            
        # 8. PACK MEMORY AND RETURN
        # Convert our state dictionary back to a JSON string for the engine
        new_trader_data = json.dumps(trader_state)
        conversions = 1
        
        return result, conversions, new_trader_data