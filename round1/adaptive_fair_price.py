import json
import numpy as np
from datamodel import OrderDepth, UserId, TradingState, Order
from typing import List, Dict

class Trader:
    def __init__(self):
        self.product = 'INTARIAN_PEPPER_ROOT'
        self.pos_limit = 80
        
        self.window = 2
        self.span = 3
        self.alpha = 2 / (self.span + 1)
        
        # EXACT Coefficients provided
        # Optimal Parameters: {'span': 20, 'window': 50, 'risk_factor': 0.01}

        # GRID SEARCH COMPLETE
# Best PnL: 80030.0
# Optimal Parameters: {'span': 3, 'window': 2, 'risk_factor': 0}

        # Best PnL: 69381.0
        # Optimal Parameters: {'span': 30, 'window': 25, 'risk_factor': 0}
        self.intercept = 0.804809
        self.c_obi_z = 0.252075
        self.c_ema_div_z = -1.354822
        self.c_ema_sq_signed = -0.093044
        
        self.risk_factor = 0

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

            # 2. STRICT LEVEL 1 OBI (Matching: bid / (bid + ask))
            bid_vol_1 = order_depth.buy_orders[best_bid]
            # Prosperity sell orders are negative, so we must absolute them
            ask_vol_1 = abs(order_depth.sell_orders[best_ask]) 

            if bid_vol_1 > 0 and ask_vol_1 > 0:
                obi_l1 = bid_vol_1 / (bid_vol_1 + ask_vol_1)
            elif bid_vol_1 > 0 and ask_vol_1 == 0:
                obi_l1 = 1.0  # Only buyers
            elif bid_vol_1 == 0 and ask_vol_1 > 0:
                obi_l1 = 0.0  # Only sellers (Matching dfc.loc[...] = 0.0)
            else:
                obi_l1 = 0.5  # Neutral fallback

            # 3. EXACT EMA DIVERGENCE (Matching: mid_price - mprice_smooth)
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
            
            # 5. GENERATE PREDICTION (Progressive Warm-up)
            current_memory_len = len(trader_state["obi_hist"])
            
            # Start predicting after just 15 ticks instead of 100
            # if current_memory_len >= 15:
            #     # Numpy will automatically calculate mean/std on whatever length the list currently is
            #     obi_mean = np.mean(trader_state["obi_hist"])
            #     obi_std = np.std(trader_state["obi_hist"], ddof=1) + 1e-8
                
            #     div_mean = np.mean(trader_state["div_hist"])
            #     div_std = np.std(trader_state["div_hist"], ddof=1) + 1e-8

            #     obi_z = (obi_l1 - obi_mean) / obi_std
            #     div_z = (current_div - div_mean) / div_std
            #     div_sq_signed = np.sign(div_z) * (div_z ** 2)

            #     pred_bps = (self.intercept + 
            #                 (self.c_obi_z * obi_z) + 
            #                 (self.c_ema_div_z * div_z) + 
            #                 (self.c_ema_sq_signed * div_sq_signed))
                
            #     expected_fair_price = mid_price * (1 + (pred_bps / 10000))

            # 5. GENERATE PREDICTION (Wait for 100 ticks to avoid NaN equivalent)
            if len(trader_state["obi_hist"]) >= min(15, self.window):
                # ddof=1 forces numpy to match pandas exactly
                obi_mean = np.mean(trader_state["obi_hist"])
                obi_std = np.std(trader_state["obi_hist"], ddof=1) + 1e-8
                
                div_mean = np.mean(trader_state["div_hist"])
                div_std = np.std(trader_state["div_hist"], ddof=1) + 1e-8

                # Z-Scores
                obi_z = (obi_l1 - obi_mean) / obi_std
                div_z = (current_div - div_mean) / div_std
                
                # Signed Squared EMA Divergence
                div_sq_signed = np.sign(div_z) * (div_z ** 2)

                # The Master Equation (calculating basis points)
                pred_bps = (self.intercept + 
                            (self.c_obi_z * obi_z) + 
                            (self.c_ema_div_z * div_z) + 
                            (self.c_ema_sq_signed * div_sq_signed))
                
                # Convert basis points to price delta
                expected_fair_price = mid_price * (1 + (pred_bps * 1.0716/ 10000)) # Included 1.0716 coz statistics told Im underpredicting

            # # 6. PASSIVE QUOTING LOGIC
            # margin = current_half_spread
            # skew = current_pos * self.risk_factor
            
            # our_bid_price = int(round(expected_fair_price - margin - skew))
            # our_ask_price = int(round(expected_fair_price + margin - skew))

            # # 7. SAFETY CLAMPS
            # our_bid_price = min(our_bid_price, best_ask - 1)
            # our_ask_price = max(our_ask_price, best_bid + 1)

            # 6. PASSIVE TO AGGRESSIVE QUOTING LOGIC
            # --- PEPPER ROOT EXECUTION: PENNYING THE MARKET ---
                
            # 1. Step inside the market spread by 1 tick to steal priority
            aggressive_half_margin = current_half_spread - 1
            
            # 2. Safety Clamps
            # Floor at 1.0: Ensure we never quote a 0-tick spread (avoids trading just to pay fees)
            # Cap: We cap it at the actual current_half_spread so we don't accidentally quote wider than the market if things get weird
            margin = max(1.0, aggressive_half_margin)
            
            # 3. Inventory Skew
            skew = current_pos * self.risk_factor
            
            # 4. Final Quotes
            our_bid_price = int(round(expected_fair_price - margin - skew))
            our_ask_price = int(round(expected_fair_price + margin - skew))

            

            # # 7. DYNAMIC SPREAD CROSSING (The "Thousands" Engine)
            # # If the model predicts a massive jump, 'our_bid_price' will naturally 
            # # calculate to be HIGHER than the 'best_ask'. 
            # # In Prosperity, sending a limit buy order higher than the current ask 
            # # automatically acts as a Market Order, sweeping the book to get you in.
            
            # # (No min/max clamps needed here anymore. Trust the math.)

            # 8. EXECUTION SIZING (Max allowed by pos_limit)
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