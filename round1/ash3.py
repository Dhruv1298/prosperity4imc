import json
import numpy as np
from datamodel import OrderDepth, UserId, TradingState, Order
from typing import List, Dict

class Trader:
    def __init__(self):
        self.product = 'ASH_COATED_OSMIUM'
        self.pos_limit = 80
        self.k_margin = 0
        self.risk_factor = 0     
        
        # --- BRAIN 1: MOMENTUM DICTIONARY (The 44k Engine) ---
        self.obi_dict = {0: -4.0, 1: -1.5, 2: 0.0, 3: 1.5, 4: 4.0}
        
        # --- BRAIN 2: VOLATILITY COEFFICIENTS (The Shield) ---
        self.v_coeffs = [0.9155, 1.0276, 1.3026] # const, o_z, d_z

    def run(self, state: TradingState) -> tuple[Dict[str, List[Order]], int, str]:
        result = {}
        trader_state = {"ema": None, "obi_hist": [], "div_hist": []}
        if state.traderData:
            try: trader_state = json.loads(state.traderData)
            except: pass

        if self.product not in state.order_depths:
            return result, 0, json.dumps(trader_state)

        order_depth = state.order_depths[self.product]
        current_pos = state.position.get(self.product, 0)

        # --- 1. ROBUST MARKET READ ---
        sell_orders = order_depth.sell_orders
        buy_orders = order_depth.buy_orders
        best_ask = min(sell_orders.keys()) if sell_orders else None
        best_bid = max(buy_orders.keys()) if buy_orders else None

        if best_ask is not None and best_bid is not None:
            mid_price = (best_ask + best_bid) / 2.0
            v_b, v_a = buy_orders[best_bid], abs(sell_orders[best_ask])
            obi = v_b / (v_b + v_a)
        elif best_ask is not None:
            mid_price, obi = float(best_ask), 0.0
        elif best_bid is not None:
            mid_price, obi = float(best_bid), 1.0
        else:
            return result, 0, json.dumps(trader_state)

        mkt_half_spread = (best_ask - best_bid) / 2.0 if (best_ask and best_bid) else 1.0

        # --- 2. STATE & EMA UPDATE ---
        if trader_state["ema"] is None: trader_state["ema"] = mid_price
        # Faster Alpha (0.15) to react better to Osmium trends
        trader_state["ema"] = (mid_price * 0.3) + (trader_state["ema"] * 0.7)
        div = mid_price - trader_state["ema"]

        trader_state["obi_hist"].append(obi)
        trader_state["div_hist"].append(div)
        
        if len(trader_state["obi_hist"]) > 50: # Fast reaction window
            trader_state["obi_hist"].pop(0)
            trader_state["div_hist"].pop(0)

        # --- 3. THE ALPHA ENGINE ---
        if len(trader_state["obi_hist"]) >= 35:
            # Stats for Z-scoring
            div_mean, div_std = np.mean(trader_state["div_hist"]), np.std(trader_state["div_hist"]) + 1e-8
            obi_mean, obi_std = np.mean(trader_state["obi_hist"]), np.std(trader_state["obi_hist"]) + 1e-8
            
            d_z = (div - div_mean) / (div_std)
            o_z = (obi - obi_mean) / obi_std

            # --- BRAIN 1: MOMENTUM WITH OVEREXTENSION CAP ---
            obi_bin = int(obi * 4.99) 
            target_bps = self.obi_dict.get(obi_bin, 0.0)
            
            # MEAN REVERSION CIRCUIT BREAKER:
            # If price is extremely overextended, we cap the momentum to prevent buying the peak
            if d_z > 0.36 and target_bps > 0:
                target_bps = 0.5  # Neutralize upside aggression
            elif d_z < -1.255 and target_bps < 0:
                target_bps = -0.5 # Neutralize downside aggression
            
            # --- BRAIN 2: VOLATILITY SHIELD ---
            vol_bps = self.v_coeffs[0] + (self.v_coeffs[1]*abs(o_z)) + (self.v_coeffs[2]*abs(d_z))

            # --- 4. FINAL QUOTE GENERATION ---
            expected_fair = mid_price * (1 + (target_bps / 10000.0))
            margin_skew =  (vol_bps)  

            print(f'Margin Skew {margin_skew}')
            
            # 2. THE DYNAMIC MARGIN EQUATION
            base_margin = 16.0  # The baseline aggression to step inside the 16-tick spread

            tick_volatility  = vol_bps
            # Now, if k=1 and volatility is 3.0, you add exactly 3 ticks to your half spread.
            vol_expansion = self.k_margin * tick_volatility
            
            # We use your formula: Base + (k * volatility)
            # Example: 2.0 + (0.5 * 7.8) = 5.9 ticks wide during chaos
            dynamic_margin = base_margin +  vol_expansion
            
            # 3. SAFETY CLAMPS
            # Floor at 2 ticks (never be too tight). Cap at 6 ticks (never let MM's push you too wide).
            margin = dynamic_margin

        # --- EXECUTION: PENNYING THE MARKET ---
            expected_fair = mid_price * (1 + (target_bps / 10000.0))
            
            # 1. Take the current market half spread and step inside by 1 tick to steal priority
            aggressive_half_margin = mkt_half_spread - 1.0
            
            # 2. Safety Clamps
            # Floor at 1.0: Never quote a 0-tick margin (that guarantees a loss after fees/variance)
            # Cap at 8.0: If the MM bots widen the book to 30, you refuse to go wider than 8
            final_half_margin = max(1.0, min(aggressive_half_margin, 8.0))
            
            # 3. Final Quotes (Using the exact half-margin, no division by 2 needed here)
            bid_pr = int(round(expected_fair - final_half_margin))
            ask_pr = int(round(expected_fair + final_half_margin))

        # 1. Pure Market Margin
            # margin = mkt_half_spread
            
            # 2. Inventory Skew
            # If long (+pos), skew is positive -> lowers both bid and ask to sell easier.
            # If short (-pos), skew is negative -> raises both bid and ask to buy easier.
            # skew = current_pos * risk_factor
            

            # bid_pr = int(round(expected_fair - dynamic_margin/2))
            # ask_pr = int(round(expected_fair + dynamic_margin/2))

            # Anti-Tunneling: Don't cross the existing spread
            # if best_ask: ask_pr = max(ask_pr, int(best_ask))
            # if best_bid: bid_pr = min(bid_pr, int(best_bid))

            result[self.product] = [
                Order(self.product, bid_pr, self.pos_limit - current_pos),
                Order(self.product, ask_pr, -self.pos_limit - current_pos)
            ]

        return result, 0, json.dumps(trader_state)