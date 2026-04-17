import json
import numpy as np
from datamodel import OrderDepth, UserId, TradingState, Order
from typing import List, Dict

class Trader:
    def __init__(self):
        # --- SHARED CONFIG ---
        self.limits = {'ASH_COATED_OSMIUM': 80, 'INTARIAN_PEPPER_ROOT': 80}
        
        # ==========================================
        # --- OSMIUM PARAMS (From ash2.py) ---
        # ==========================================
        self.os_k_margin = 0
        self.os_risk_factor = 0     
        self.os_obi_dict = {0: -4.0, 1: -1.5, 2: 0.0, 3: 1.5, 4: 4.0}
        self.os_v_coeffs = [0.9155, 1.0276, 1.3026] # const, o_z, d_z
        self.os_alpha = 0.3
        self.os_window = 50
        self.os_warmup = 35

        # ==========================================
        # --- PEPPER ROOT PARAMS (From adaptive_fair_price.py) ---
        # ==========================================
        self.pr_window = 2
        self.pr_span = 3
        self.pr_alpha = 2 / (self.pr_span + 1) # 0.5
        self.pr_intercept = 0.804809
        self.pr_c_obi_z = 0.252075
        self.pr_c_ema_div_z = -1.354822
        self.pr_c_ema_sq_signed = -0.093044
        self.pr_risk_factor = 0
        self.pr_prediction_multiplier = 1.0716

    def run(self, state: TradingState) -> tuple[Dict[str, List[Order]], int, str]:
        result = {}
        conversions = 0
        
        # Initialize or load global state for all products
        all_trader_data = {}
        if state.traderData:
            try:
                all_trader_data = json.loads(state.traderData)
            except Exception:
                pass

        # --- ASSET LOOP ---
        for product in ['ASH_COATED_OSMIUM', 'INTARIAN_PEPPER_ROOT']:
            if product not in state.order_depths:
                continue
            
            # Setup product-specific sub-state
            if product not in all_trader_data:
                all_trader_data[product] = {"ema": None, "obi_hist": [], "div_hist": []}
            
            p_state = all_trader_data[product]
            order_depth = state.order_depths[product]
            current_pos = state.position.get(product, 0)
            orders: List[Order] = []

            # 1. READ MARKET
            sell_orders = order_depth.sell_orders
            buy_orders = order_depth.buy_orders
            
            if len(sell_orders) == 0 or len(buy_orders) == 0:
                continue

            best_ask = min(sell_orders.keys())
            best_bid = max(buy_orders.keys())
            mid_price = (best_ask + best_bid) / 2.0
            
            current_spread = best_ask - best_bid
            current_half_spread = current_spread / 2.0

            # 2. OBI CALCULATION (Strict Level 1 matching)
            bid_vol_1 = buy_orders[best_bid]
            ask_vol_1 = abs(sell_orders[best_ask]) 

            if bid_vol_1 > 0 and ask_vol_1 > 0:
                obi = bid_vol_1 / (bid_vol_1 + ask_vol_1)
            elif bid_vol_1 > 0 and ask_vol_1 == 0:
                obi = 1.0  
            elif bid_vol_1 == 0 and ask_vol_1 > 0:
                obi = 0.0  
            else:
                obi = 0.5  

            # 3. UPDATE PRODUCT HISTORY
            alpha = self.os_alpha if product == 'ASH_COATED_OSMIUM' else self.pr_alpha
            window = self.os_window if product == 'ASH_COATED_OSMIUM' else self.pr_window

            if p_state["ema"] is None: 
                p_state["ema"] = mid_price
                
            p_state["ema"] = (mid_price * alpha) + (p_state["ema"] * (1 - alpha))
            current_div = mid_price - p_state["ema"]

            p_state["obi_hist"].append(obi)
            p_state["div_hist"].append(current_div)
            if len(p_state["obi_hist"]) > window:
                p_state["obi_hist"].pop(0)
                p_state["div_hist"].pop(0)

            # 4. BRANCH LOGIC BY ASSET
            history_len = len(p_state["obi_hist"])
            
            if product == 'ASH_COATED_OSMIUM' and history_len >= self.os_warmup:
                # --- OSMIUM STRATEGY (ash2.py) ---
                div_mean, div_std = np.mean(p_state["div_hist"]), np.std(p_state["div_hist"]) + 1e-8
                obi_mean, obi_std = np.mean(p_state["obi_hist"]), np.std(p_state["obi_hist"]) + 1e-8
                
                d_z = (current_div - div_mean) / div_std
                o_z = (obi - obi_mean) / obi_std

                obi_bin = int(obi * 4.99) 
                target_bps = self.os_obi_dict.get(obi_bin, 0.0)
                
                if d_z > 0.36 and target_bps > 0: target_bps = 0.5
                elif d_z < -1.255 and target_bps < 0: target_bps = -0.5
                
                vol_bps = self.os_v_coeffs[0] + (self.os_v_coeffs[1]*abs(o_z)) + (self.os_v_coeffs[2]*abs(d_z))

                expected_fair = mid_price * (1 + (target_bps / 10000.0))
                
                # # Dynamic Margin Equation exactly as provided
                # base_margin = 16.0  
                # tick_volatility = vol_bps
                # vol_expansion = self.os_k_margin * tick_volatility
                # dynamic_margin = base_margin + vol_expansion
                
                # bid_pr = int(round(expected_fair - dynamic_margin/2))
                # ask_pr = int(round(expected_fair + dynamic_margin/2))

                    # --- EXECUTION: PENNYING THE MARKET ---
                expected_fair = mid_price * (1 + (target_bps / 10000.0))
                
                # 1. Take the current market half spread and step inside by 1 tick to steal priority
                aggressive_half_margin = current_half_spread - 1.0
                
                # 2. Safety Clamps
                # Floor at 1.0: Never quote a 0-tick margin (that guarantees a loss after fees/variance)
                # Cap at 8.0: If the MM bots widen the book to 30, you refuse to go wider than 8
                final_half_margin = max(1.0, min(aggressive_half_margin, 8.0))
                
                # 3. Final Quotes (Using the exact half-margin, no division by 2 needed here)
                bid_pr = int(round(expected_fair - final_half_margin))
                ask_pr = int(round(expected_fair + final_half_margin))

                # Limits and execution
                limit = self.limits[product]
                orders.append(Order(product, bid_pr, limit - current_pos))
                orders.append(Order(product, ask_pr, -limit - current_pos))
                result[product] = orders

            elif product == 'INTARIAN_PEPPER_ROOT' and history_len >= min(15, self.pr_window):
                # --- PEPPER ROOT STRATEGY (adaptive_fair_price.py) ---
                obi_mean = np.mean(p_state["obi_hist"])
                obi_std = np.std(p_state["obi_hist"], ddof=1) + 1e-8
                
                div_mean = np.mean(p_state["div_hist"])
                div_std = np.std(p_state["div_hist"], ddof=1) + 1e-8

                obi_z = (obi - obi_mean) / obi_std
                div_z = (current_div - div_mean) / div_std
                div_sq_signed = np.sign(div_z) * (div_z ** 2)

                pred_bps = (self.pr_intercept + 
                            (self.pr_c_obi_z * obi_z) + 
                            (self.pr_c_ema_div_z * div_z) + 
                            (self.pr_c_ema_sq_signed * div_sq_signed))
                
                expected_fair_price = mid_price * (1 + (pred_bps * self.pr_prediction_multiplier / 10000))

                            # --- PEPPER ROOT EXECUTION: PENNYING THE MARKET ---
                
                # 1. Step inside the market spread by 1 tick to steal priority
                aggressive_half_margin = current_half_spread - 1.0
                
                # 2. Safety Clamps
                # Floor at 1.0: Ensure we never quote a 0-tick spread (avoids trading just to pay fees)
                # Cap: We cap it at the actual current_half_spread so we don't accidentally quote wider than the market if things get weird
                margin = max(1.0, aggressive_half_margin)
                
                # 3. Inventory Skew
                skew = current_pos * self.pr_risk_factor
                
                # 4. Final Quotes
                our_bid_price = int(round(expected_fair_price - margin - skew))
                our_ask_price = int(round(expected_fair_price + margin - skew))

                limit = self.limits[product]
                max_buy_qty = limit - current_pos
                max_sell_qty = -limit - current_pos

                if max_buy_qty > 0: orders.append(Order(product, our_bid_price, max_buy_qty))
                if max_sell_qty < 0: orders.append(Order(product, our_ask_price, max_sell_qty))
                result[product] = orders

        return result, conversions, json.dumps(all_trader_data)