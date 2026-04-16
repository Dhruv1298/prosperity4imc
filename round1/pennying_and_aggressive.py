import json
import numpy as np
from datamodel import OrderDepth, UserId, TradingState, Order
from typing import List, Dict

class Trader:
    def __init__(self):
        self.product = 'INTARIAN_PEPPER_ROOT'
        self.pos_limit = 80
        
        # 1. THE TRUE STATISTICAL BASELINE
        # Reverted back to the mathematically sound parameters
        self.window = 2
        self.span = 3
        self.alpha = 2 / (self.span + 1)
        self.risk_factor = 0.0  # Asset is mean-reverting, trust the alpha completely
        
        # 2. EXACT COEFFICIENTS
        self.intercept = 0.804809
        self.c_obi_z = 0.252075
        self.c_ema_div_z = -1.354822
        self.c_ema_sq_signed = -0.093044

    def run(self, state: TradingState) -> tuple[Dict[str, List[Order]], int, str]:
        result = {}
        conversions = 0
        
        trader_state = {"ema": None, "obi_hist": [], "div_hist": []}
        if state.traderData:
            try:
                trader_state = json.loads(state.traderData)
            except Exception:
                pass

        if self.product not in state.order_depths:
            return result, conversions, json.dumps(trader_state)

        order_depth: OrderDepth = state.order_depths[self.product]
        current_pos = state.position.get(self.product, 0)

        if len(order_depth.sell_orders) > 0 and len(order_depth.buy_orders) > 0:
            
            # 1. READ THE MARKET 
            best_ask = min(order_depth.sell_orders.keys())
            best_bid = max(order_depth.buy_orders.keys())
            mid_price = (best_ask + best_bid) / 2.0
            
            current_spread = best_ask - best_bid
            current_half_spread = current_spread / 2.0

            # 2. STRICT LEVEL 1 OBI 
            bid_vol_1 = order_depth.buy_orders[best_bid]
            ask_vol_1 = abs(order_depth.sell_orders[best_ask]) 

            if bid_vol_1 > 0 and ask_vol_1 > 0:
                obi_l1 = bid_vol_1 / (bid_vol_1 + ask_vol_1)
            elif bid_vol_1 > 0 and ask_vol_1 == 0:
                obi_l1 = 1.0  
            elif bid_vol_1 == 0 and ask_vol_1 > 0:
                obi_l1 = 0.0  
            else:
                obi_l1 = 0.5  

            # 3. EXACT EMA DIVERGENCE 
            if trader_state["ema"] is None:
                trader_state["ema"] = mid_price
            
            trader_state["ema"] = (mid_price * self.alpha) + (trader_state["ema"] * (1 - self.alpha))
            current_div = mid_price - trader_state["ema"]

            # 4. STORE ROLLING HISTORY
            trader_state["obi_hist"].append(obi_l1)
            trader_state["div_hist"].append(current_div)

            if len(trader_state["obi_hist"]) > self.window:
                trader_state["obi_hist"].pop(0)
                trader_state["div_hist"].pop(0)

            expected_fair_price = mid_price
            
            # 5. GENERATE PREDICTION 
            if len(trader_state["obi_hist"]) >= self.window:
                obi_mean = np.mean(trader_state["obi_hist"])
                obi_std = np.std(trader_state["obi_hist"], ddof=1) + 1e-8
                
                div_mean = np.mean(trader_state["div_hist"])
                div_std = np.std(trader_state["div_hist"], ddof=1) + 1e-8

                obi_z = (obi_l1 - obi_mean) / obi_std
                div_z = (current_div - div_mean) / div_std
                div_sq_signed = np.sign(div_z) * (div_z ** 2)

                pred_bps = (self.intercept + 
                            (self.c_obi_z * obi_z) + 
                            (self.c_ema_div_z * div_z) + 
                            (self.c_ema_sq_signed * div_sq_signed))
                
                expected_fair_price = mid_price * (1 + (pred_bps / 10000))

            # 6. HYBRID EXECUTION ENGINE (Pennying + Threshold Taking)
            skew = current_pos * self.risk_factor
            adj_fair_price = expected_fair_price - skew
            
            # Baseline: Sit passively at the edges
            our_bid_price = best_bid
            our_ask_price = best_ask
            
            # --- AGGRESSIVE BUY LOGIC ---
            if adj_fair_price >= best_ask:
                # THRESHOLD TAKER: Massive breakout predicted. Sweep the book.
                our_bid_price = int(round(adj_fair_price - current_half_spread))
            elif adj_fair_price > best_bid + 0.5:
                # PENNYING: Moderate upward drift. Jump the queue to steal fills.
                our_bid_price = min(best_bid + 1, best_ask - 1)
                our_bid_price = max(our_bid_price, best_bid) # Safety fallback

            # --- AGGRESSIVE SELL LOGIC ---
            if adj_fair_price <= best_bid:
                # THRESHOLD TAKER: Massive crash predicted. Dump into the bids.
                our_ask_price = int(round(adj_fair_price + current_half_spread))
            elif adj_fair_price < best_ask - 0.5:
                # PENNYING: Moderate downward drift. Undercut the ask queue.
                our_ask_price = max(best_ask - 1, best_bid + 1)
                our_ask_price = min(our_ask_price, best_ask) # Safety fallback


            # 7. EXECUTION SIZING (Max allowed by pos_limit)
            orders: List[Order] = []
            max_buy_qty = self.pos_limit - current_pos
            max_sell_qty = -self.pos_limit - current_pos

            if max_buy_qty > 0:
                orders.append(Order(self.product, our_bid_price, max_buy_qty))
            
            if max_sell_qty < 0:
                orders.append(Order(self.product, our_ask_price, max_sell_qty))

            result[self.product] = orders

        new_trader_data = json.dumps(trader_state)
        return result, conversions, new_trader_data