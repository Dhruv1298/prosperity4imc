import json
import numpy as np
from datamodel import OrderDepth, UserId, TradingState, Order
from typing import List, Dict

class Trader:
    def __init__(self):
        self.product = 'INTARIAN_PEPPER_ROOT'
        self.pos_limit = 20
        self.window = 100
        self.span = 50
        self.alpha = 2 / (self.span + 1)

    def run(self, state: TradingState):
        result = {}
        conversions = 0
        
        # 1. UNPACK MEMORY (Serialization)
        # We store: {"ema": val, "obi_hist": [], "div_hist": []}
        trader_state = {"ema": None, "obi_hist": [], "div_hist": []}
        if state.traderData:
            try:
                trader_state = json.loads(state.traderData)
            except:
                pass

        if self.product not in state.order_depths:
            return result, conversions, json.dumps(trader_state)

        order_depth: OrderDepth = state.order_depths[self.product]
        current_pos = state.position.get(self.product, 0)

        if len(order_depth.sell_orders) > 0 and len(order_depth.buy_orders) > 0:
            # 2. READ MARKET
            best_ask = min(order_depth.sell_orders.keys())
            best_bid = max(order_depth.buy_orders.keys())
            mid_price = (best_ask + best_bid) / 2.0
            
            # Raw OBI
            ask_vol = abs(sum(order_depth.sell_orders.values()))
            bid_vol = sum(order_depth.buy_orders.values())
            obi = (bid_vol - ask_vol) / (bid_vol + ask_vol)

            # 3. UPDATE EMA & DIVERGENCE
            if trader_state["ema"] is None:
                trader_state["ema"] = mid_price
            
            trader_state["ema"] = (mid_price * self.alpha) + (trader_state["ema"] * (1 - self.alpha))
            current_div = mid_price - trader_state["ema"]

            # 4. UPDATE ROLLING HISTORY
            trader_state["obi_hist"].append(obi)
            trader_state["div_hist"].append(current_div)

            # Keep only the window size (100)
            if len(trader_state["obi_hist"]) > self.window:
                trader_state["obi_hist"].pop(0)
                trader_state["div_hist"].pop(0)

            # 5. CALCULATE Z-SCORES & SIGNAL
            # We need a full window for the math to be valid
            if len(trader_state["obi_hist"]) >= self.window:
                obi_z = (obi - np.mean(trader_state["obi_hist"])) / (np.std(trader_state["obi_hist"]) + 1e-6)
                div_z = (current_div - np.mean(trader_state["div_hist"])) / (np.std(trader_state["div_hist"]) + 1e-6)
                div_sq_signed = np.sign(div_z) * (div_z ** 2)

                # YOUR MASTER EQUATION
                # Expected Return (bps) = 0.8 + 0.25(OBI_Z) - 1.35(EMA_Z) - 0.09(EMA_sq_signed)
                pred_bps = 0.8 + (0.25 * obi_z) - (1.35 * div_z) - (0.09 * div_sq_signed)
                
                # Convert prediction to a price anchor
                # 1 bps = 0.0001
                expected_fair_price = mid_price * (1 + (pred_bps / 10000))
            else:
                # Early ticks fallback
                expected_fair_price = mid_price

            # 6. INVENTORY SKEW (Your logic)
            risk_factor = 0.5 
            skew = current_pos * risk_factor
            
            # 7. QUOTING AROUND PREDICTED FAIR PRICE
            # We anchor to where the price IS GOING, not where it was.
            our_bid_price = int(round(expected_fair_price - 1 - skew))
            our_ask_price = int(round(expected_fair_price + 1 - skew))

            # 8. EXECUTE WITH LIMITS
            orders: List[Order] = []
            max_buy_qty = self.pos_limit - current_pos
            max_sell_qty = -self.pos_limit - current_pos

            if max_buy_qty > 0:
                orders.append(Order(self.product, our_bid_price, min(5, max_buy_qty)))
            
            if max_sell_qty < 0:
                orders.append(Order(self.product, our_ask_price, max(-5, max_sell_qty)))

            result[self.product] = orders

        # 9. PACK AND RETURN
        new_trader_data = json.dumps(trader_state)
        return result, conversions, new_trader_data