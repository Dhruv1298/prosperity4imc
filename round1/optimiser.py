import subprocess
import re
import itertools
import os

# 1. Define your Grid Search space
spans = [2, 3, 5 ,10,]
windows = [2, 3, 5, 10]
risk_factors = [0]

base_file = "adaptive_fair_price.py"
temp_file = "temp_algo.py"
day_to_test = "1--1" # Round 1, Day 0

best_pnl = -float('inf')
best_params = {}

print("Starting Grid Search...")
print("-" * 40)

# Read the original algorithm code
with open(base_file, "r") as f:
    base_code = f.read()

# 2. Iterate through all combinations
for span, window, risk in itertools.product(spans, windows, risk_factors):
    
    # Inject the new parameters into the code using Regex
    new_code = re.sub(r'self\.span\s*=\s*\d+', f'self.span = {span}', base_code)
    new_code = re.sub(r'self\.window\s*=\s*\d+', f'self.window = {window}', new_code)
    new_code = re.sub(r'self\.risk_factor\s*=\s*[\d\.]+', f'self.risk_factor = {risk}', new_code)
    
    # Save the temporary file
    with open(temp_file, "w") as f:
        f.write(new_code)
        
    print(f"Testing: Span={span}, Window={window}, Risk={risk}...")
    
    # 3. Run the backtester via subprocess
    command = ["python", "-m", "prosperity4bt", temp_file, day_to_test]
    
    try:
        # Capture the output of the CLI
        result = subprocess.run(command, capture_output=True, text=True, check=True)
        output = result.stdout
        
        # 4. Parse the PnL from the output table
        # prosperity4bt usually prints a table with the product and final PnL
        # Looking for a line like: "INTARIAN_PEPPER_ROOT  | 1944.0"
        match = re.search(r'INTARIAN_PEPPER_ROOT:\s*([-\d,\.]+)', output)        
        if match:
            # Clean up formatting artifacts to extract the float
            pnl_str = match.group(1).replace(',', '')
            pnl = float(pnl_str)
            print(f"Result PnL: {pnl}")
            
            if pnl > best_pnl:
                best_pnl = pnl
                best_params = {'span': span, 'window': window, 'risk_factor': risk}
        else:
            print("Could not parse PnL from output. Check log manually.")
            
    except subprocess.CalledProcessError as e:
        print(f"Error running backtest: {e.stderr}")

# 5. Cleanup and Results
if os.path.exists(temp_file):
    os.remove(temp_file)

print("-" * 40)
print("GRID SEARCH COMPLETE")
print(f"Best PnL: {best_pnl}")
print(f"Optimal Parameters: {best_params}")