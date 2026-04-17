import subprocess
import itertools
import re
import os
import time

def run_optimizer():
    # 1. DEFINE YOUR SEARCH GRID
 # 1. DEFINE YOUR SEARCH GRID
    # We sweep lower on k_margin because Brain 2 already accounts for the baseline volatility.
    # We want to find the exact sweet spot between "getting filled" and "dodging toxic flow."
    k_margins = [0,1, 2, 5, 10, 20]
    
    # We sweep wider on risk_factor. Because you are using "Agreement Skew," 
    # it only triggers as an emergency brake. You might need a massive brake (e.g., 2.0) 
    # when the trend suddenly violently flips against your inventory.
    risk_factors = [0.0]

    # 2. LOAD THE TEMPLATE
    try:
        with open("ash2.py", "r") as f:
            template = f.read()
    except FileNotFoundError:
        print("Error: Could not find 'trader_template.py'. Please create it.")
        return

    best_pnl = -float('inf')
    best_params = {}
    results_log = []

    print(f"Starting Grid Search: {len(k_margins) * len(risk_factors)} combinations...\n")
    start_time = time.time()

    # 3. RUN THE GRID
    for k, rf in itertools.product(k_margins, risk_factors):
        
        # Inject the current grid parameters into the code
        current_code = template.replace("K_MARGIN_PLACEHOLDER", str(k))
        current_code = current_code.replace("RISK_FACTOR_PLACEHOLDER", str(rf))
        
        temp_filename = "temp_trader_opt.py"
        with open(temp_filename, "w") as f:
            f.write(current_code)

        # 4. EXECUTE THE LOCAL BACKTESTER (Windows Shell Fix)
        # Combine the command into a single string
        command = f"python3 -m prosperity4bt {temp_filename} 1 --merge-pnl"
        
    
        
        try:
            # Run silently, capture the console output
            result = subprocess.run(command, capture_output=True, text=True)
            output = result.stdout
            
            #5. PARSE THE TOTAL PROFIT
            # Find ALL instances of "Total profit:" in the output
            matches = re.findall(r"Total profit:\s*([-\d,]+)", output)
            
            if matches:
                match = matches[-1]
                # Clean the comma and convert to integer
                pnl = int(match.replace(",", ""))
                print(f"[TEST] k_margin: {k:<4} | risk_factor: {rf:<3}  =>  PnL: {pnl:,}")
                
                results_log.append({'k': k, 'rf': rf, 'pnl': pnl})
                
                if pnl > best_pnl:
                    best_pnl = pnl
                    best_params = {'k': k, 'rf': rf}
            else:
                print(f"[TEST] k_margin: {k:<4} | risk_factor: {rf:<3}  =>  FAILED TO PARSE PNL")
                
        except Exception as e:
            print(f"Error running backtest for k={k}, rf={rf}: {e}")

    # Cleanup temp file
    if os.path.exists(temp_filename):
        os.remove(temp_filename)

    # 6. PRINT RESULTS
    print("\n" + "="*50)
    print(f"OPTIMIZATION COMPLETE in {round(time.time() - start_time, 1)} seconds")
    print("="*50)
    print(f"BEST PNL:    {best_pnl:,}")
    print(f"BEST PARAMS: k_margin = {best_params.get('k')}, risk_factor = {best_params.get('rf')}")
    print("="*50)

if __name__ == "__main__":
    run_optimizer()