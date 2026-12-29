import pandas as pd
import numpy as np
import matplotlib.pyplot as plt
import seaborn as sns
from scipy.stats import spearmanr
from sklearn.feature_selection import mutual_info_classif
import warnings
warnings.filterwarnings('ignore')
from scipy import stats
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler
from sklearn.model_selection import cross_val_score

# load data
file_path = r"C:\Users\lyoga\Desktop\NTU\6001AI ALGORITHMS FUNDAMENTALS & APPLICATION\assignment\tsunami\earthquake_data_tsunami.csv"
df = pd.read_csv(file_path)

# Quick check for data redundancy
def quick_check(df):
    features = ['magnitude', 'sig', 'mmi', 'cdi']
    corr_matrix = df[features].corr().abs()
    
    print("Quick Leakage Check:")
    print("-" * 40)
    
    pairs_to_check = [
        ('sig', 'magnitude'), 
        ('mmi', 'cdi'), 
        ('sig', 'mmi'), 
        ('sig', 'cdi')
    ]
    
    for feat1, feat2 in pairs_to_check:
        if feat1 in corr_matrix.index and feat2 in corr_matrix.columns:
            corr = corr_matrix.loc[feat1, feat2]
            print(f"{feat1} ↔ {feat2}: r = {corr:.3f}", end=" → ")
            
            if corr > 0.8:
                print("High correlation (suggest using only one)")
            elif corr > 0.6:
                print("Moderate correlation (use with caution)")
            else:
                print("Relatively independent (can use both)")
    
    print("\n" + "-" * 40)

    return corr_matrix

# Run quick check
correlation_results = quick_check(df)

"""
Proper leakage diagnosis for earthquake prediction
"""
def leakage_diagnosis(df, target='tsunami'):

    # feature
    suspicious_features = ['magnitude', 'sig', 'mmi', 'cdi']
    
    print("=== LEAKAGE DIAGNOSIS ===")
    print("=" * 40)
    
    
    # leakage check
    print("\n2. FEATURE-TARGET CORRELATIONS (checking real leakage):")
    print("-" * 40)
    
    if target in df.columns:
        leakage_found = False
        for feature in suspicious_features:
            if feature in df.columns:
                corr = df[feature].corr(df[target])
                print(f"  {feature} → {target}: r = {corr:.3f}")
                
                if feature in ['sig', 'mmi', 'cdi'] and abs(corr) > 0.3:
                    print(f"      POTENTIAL LEAKAGE! {feature} is post-event")
                    leakage_found = True
        
        if not leakage_found:
            print("  No strong leakage patterns detected")
    else:
        print(f"  Target column '{target}' not found in dataframe")
    
    # PART 3: time sequence
    print("\n3. TEMPORAL ANALYSIS:")
    print("-" * 30)
    
    time_cols = [col for col in ['Year', 'Date', 'timestamp'] if col in df.columns]
    if time_cols:
        print(f"  Time columns available: {time_cols}")
        print("  Consider time-based cross-validation to avoid temporal leakage")
    else:
        print("  No time columns found - temporal leakage cannot be assessed")
    
    print("\n" + "=" * 40)
    

leakage_diagnosis(df, target='tsunami')


'''need more code to create new features'''



