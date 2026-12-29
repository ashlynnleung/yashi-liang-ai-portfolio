import pandas as pd
import numpy as np
import matplotlib.pyplot as plt
import cartopy.crs as ccrs
import cartopy.feature as cfeature
import seaborn as sns
from sklearn.model_selection import train_test_split
from sklearn.preprocessing import StandardScaler
from sklearn.ensemble import RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import PolynomialFeatures
from sklearn.metrics import classification_report, roc_auc_score
from sklearn.metrics import accuracy_score, classification_report, roc_auc_score, confusion_matrix
from sklearn.metrics import precision_recall_curve, roc_curve, auc


# 加载数据
file_path = r"C:\Users\lyoga\Desktop\NTU\6001AI ALGORITHMS FUNDAMENTALS & APPLICATION\assignment\tsunami\earthquake_data_tsunami.csv"
df = pd.read_csv(file_path)

# Set font style and configurations
plt.rcParams['font.sans-serif'] = ['Arial', 'DejaVu Sans', 'Liberation Sans']
plt.rcParams['axes.unicode_minus'] = False
sns.set_style("whitegrid")

# ==================== 1. Data Overview ====================
print("="*60)
print("1. Dataset Overview")
print("="*60)
print(f"Dataset shape: {df.shape}")
print(f"Rows: {df.shape[0]}, Columns: {df.shape[1]}\n")

print("First 5 rows of data:")
print(df.head())
print("\nData types:")
print(df.dtypes)
print("\nBasic data info:")
print(df.info())

print("\nDescriptive statistics:")
print(df.describe().T)

# ==================== 2. Missing Value Analysis ====================
print("\n" + "="*60)
print("2. Missing Value Analysis")
print("="*60)
missing_data = df.isnull().sum()
missing_percent = (missing_data / len(df)) * 100
missing_df = pd.DataFrame({
    'Missing Count': missing_data,
    'Missing Percentage(%)': missing_percent.round(2)
})
print("Missing values by column:")
print(missing_df[missing_df['Missing Count'] > 0])

# ==================== 3. Target Variable Distribution ====================
print("\n" + "="*60)
print("3. Target Variable Distribution (tsunami)")
print("="*60)

plt.figure(figsize=(15, 5))

# Subplot 1: Pie chart
plt.subplot(1, 3, 1)
tsunami_counts = df['tsunami'].value_counts()
colors = ['#FF6B6B', '#4ECDC4']
plt.pie(tsunami_counts.values, labels=['No Tsunami (0)', 'Tsunami (1)'], 
        autopct='%1.1f%%', colors=colors, startangle=90,
        wedgeprops={'edgecolor': 'white', 'linewidth': 2})
plt.title('Tsunami Occurrence Proportion', fontsize=14, fontweight='bold')

# Subplot 2: Bar chart
plt.subplot(1, 3, 2)
ax = sns.countplot(data=df, x='tsunami', palette=colors, hue='tsunami', legend=False)
plt.title('Tsunami Occurrence Count', fontsize=14, fontweight='bold')
plt.xlabel('Tsunami Occurrence (0=No, 1=Yes)')
plt.ylabel('Count')

# Add value labels
for p in ax.patches:
    ax.annotate(f'{int(p.get_height())}', 
                (p.get_x() + p.get_width() / 2., p.get_height()),
                ha='center', va='center', fontsize=12, color='black',
                xytext=(0, 5), textcoords='offset points')

# Subplot 3: Yearly statistics
plt.subplot(1, 3, 3)
if 'Year' in df.columns:
    yearly_tsunami = df.groupby('Year')['tsunami'].mean() * 100
    yearly_tsunami.plot(kind='bar', color=colors[1], edgecolor='black')
    plt.title('Tsunami Percentage by Year (%)', fontsize=14, fontweight='bold')
    plt.xlabel('Year')
    plt.ylabel('Tsunami Percentage (%)')
    plt.xticks(rotation=45)

plt.tight_layout()
plt.show()

# ==================== 4. Numerical Feature Distributions ====================
print("\n" + "="*60)
print("4. Numerical Feature Distributions")
print("="*60)

# Select numerical features
numerical_features = ['magnitude', 'cdi', 'mmi', 'sig', 'nst', 'dmin', 'gap', 'depth', 'latitude', 'longitude', 'Year', 'Month', 'tsunami']
numerical_features = [col for col in numerical_features if col in df.columns]

# Create distribution plots
fig, axes = plt.subplots(3, 3, figsize=(15, 12))
axes = axes.flat

for i, feature in enumerate(numerical_features[:9]):
    if i < len(axes):
        # Histogram + KDE
        sns.histplot(data=df, x=feature, kde=True, ax=axes[i], 
                     color='skyblue', edgecolor='black', bins=30)
        axes[i].set_xlim(left=0)

        # Add statistical information
        mean_val = df[feature].mean()
        median_val = df[feature].median()
        
        axes[i].axvline(mean_val, color='red', linestyle='--', linewidth=2, 
                       label=f'Mean: {mean_val:.2f}')
        axes[i].axvline(median_val, color='green', linestyle='--', linewidth=2,
                       label=f'Median: {median_val:.2f}')
        
        axes[i].set_title(f'{feature} Distribution', fontsize=12, fontweight='bold')
        axes[i].set_xlabel(feature)
        axes[i].set_ylabel('Frequency')
        axes[i].legend(fontsize=9)
        
        # Add skewness and kurtosis
        skewness = df[feature].skew()
        kurt = df[feature].kurtosis()
        axes[i].text(0.02, 0.95, f'Skewness: {skewness:.2f}\nKurtosis: {kurt:.2f}',
                    transform=axes[i].transAxes, fontsize=9,
                    verticalalignment='top', 
                    bbox=dict(boxstyle='round', facecolor='wheat', alpha=0.5))

# Hide extra subplots
for j in range(i+1, len(axes)):
    axes[j].set_visible(False)

plt.tight_layout()
plt.show()

# ==================== 5. Box Plots - Outlier Detection ====================
print("\n" + "="*60)
print("5. Numerical Feature Outlier Detection")
print("="*60)

fig, axes = plt.subplots(3, 3, figsize=(15, 12))
axes = axes.flat

for i, feature in enumerate(numerical_features[:9]):
    if i < len(axes):
        # Create box plot
        sns.boxplot(data=df, y=feature, ax=axes[i], color='lightcoral')
        
        # Calculate outliers
        Q1 = df[feature].quantile(0.25)
        Q3 = df[feature].quantile(0.75)
        IQR = Q3 - Q1
        lower_bound = Q1 - 1.5 * IQR
        upper_bound = Q3 + 1.5 * IQR
        outliers = df[(df[feature] < lower_bound) | (df[feature] > upper_bound)]
        
        axes[i].set_title(f'{feature} Box Plot', fontsize=12, fontweight='bold')
        axes[i].set_ylabel(feature)
        
        # Add outlier information
        if len(outliers) > 0:
            axes[i].text(0.05, 0.95, f'Outliers: {len(outliers)}\n({len(outliers)/len(df)*100:.1f}%)',
                        transform=axes[i].transAxes, fontsize=10,
                        verticalalignment='top',
                        bbox=dict(boxstyle='round', facecolor='yellow', alpha=0.5))
        else:
            axes[i].text(0.05, 0.95, 'No Outliers',
                        transform=axes[i].transAxes, fontsize=10,
                        verticalalignment='top',
                        bbox=dict(boxstyle='round', facecolor='lightgreen', alpha=0.5))

# Hide extra subplots
for j in range(i+1, len(axes)):
    axes[j].set_visible(False)

plt.tight_layout()
plt.show()

# ==================== 6. Correlation Analysis ====================
print("\n" + "="*60)
print("6. Feature Correlation Analysis")
print("="*60)

# Calculate correlation matrix
correlation_cols = numerical_features
corr_matrix = df[correlation_cols].corr()

plt.figure(figsize=(12, 10))
mask = np.triu(np.ones_like(corr_matrix, dtype=bool))
cmap = sns.diverging_palette(230, 20, as_cmap=True)

sns.heatmap(corr_matrix, cmap=cmap, center=0,
            square=True, linewidths=.5, cbar_kws={"shrink": .8},
            annot=True, fmt='.2f', annot_kws={'size': 10})

plt.title('Feature Correlation Heatmap', fontsize=16, fontweight='bold', pad=20)
plt.tight_layout()
plt.show()

# Analyze correlation with tsunami
if 'tsunami' in df.columns:
    print("\nFeatures with highest correlation to tsunami:")
    tsunami_corr = corr_matrix['tsunami'].drop('tsunami').sort_values(ascending=False)
    print(tsunami_corr.head(10))

# ==================== 7. Features vs Target Variable Relationship ====================
print("\n" + "="*60)
print("7. Relationship between Features and Tsunami Occurrence")
print("="*60)

if 'tsunami' in df.columns:
    # Select top 5 features with highest correlation to tsunami
    top_features = tsunami_corr.abs().sort_values(ascending=False).head(5).index.tolist()
    
    fig, axes = plt.subplots(2, 3, figsize=(15, 10))
    axes = axes.flat
    
    for i, feature in enumerate(top_features[:6]):
        if i < len(axes):
            # Violin plot + box plot combination
            ax = axes[i]
            
            # Create violin plot
            sns.violinplot(data=df, x='tsunami', y=feature, ax=ax, 
                          palette=colors, inner='box', cut=0)
            
            # Add mean markers
            means = df.groupby('tsunami')[feature].mean()
            for j, mean_val in enumerate(means):
                ax.scatter(j, mean_val, color='black', s=100, marker='o', 
                          label='Mean' if j == 0 else "", zorder=5)
            
            ax.set_title(f'{feature} vs Tsunami', fontsize=12, fontweight='bold')
            ax.set_xlabel('Tsunami Occurrence (0=No, 1=Yes)')
            ax.set_ylabel(feature)
            if i == 0:
                ax.legend()
    
    # Hide extra subplots
    for j in range(i+1, len(axes)):
        axes[j].set_visible(False)
    
    plt.tight_layout()
    plt.show()

# ==================== 8. Geographical Distribution Visualization ====================
print("\n" + "="*60)
print("8. Earthquake Geographical Distribution")
print("="*60)

if all(col in df.columns for col in ['longitude', 'latitude']):
    try:
        # ============ Method 1: Using Cartopy (Professional Mapping Library) ============
        import cartopy.crs as ccrs
        import cartopy.feature as cfeature
        
        print("Creating earthquake distribution map with Cartopy background...")
        
        # Create figure with map projection
        fig = plt.figure(figsize=(18, 12))
        
        # Use PlateCarree projection (latitude/longitude coordinates)
        ax = plt.axes(projection=ccrs.PlateCarree())
        
        # Set map extent (global or specific region)
        ax.set_global()  # Show entire globe
        # Or set specific extent: ax.set_extent([-180, 180, -90, 90], crs=ccrs.PlateCarree())
        
        # Add map features
        ax.add_feature(cfeature.LAND, facecolor='lightgray', alpha=0.5)
        ax.add_feature(cfeature.OCEAN, facecolor='lightblue', alpha=0.3)
        ax.add_feature(cfeature.COASTLINE, linewidth=0.5, alpha=0.8)
        ax.add_feature(cfeature.BORDERS, linestyle=':', linewidth=0.5, alpha=0.5)
        
        # Add latitude/longitude grid
        gl = ax.gridlines(draw_labels=True, linewidth=0.5, color='gray', 
                          alpha=0.5, linestyle='--')
        gl.top_labels = False    # Don't show top labels
        gl.right_labels = False  # Don't show right labels

        # Mark tsunami events
        if 'tsunami' in df.columns:
            tsunami_df = df[df['tsunami'] == 1]
            if len(tsunami_df) > 0:
                ax.scatter(tsunami_df['longitude'], tsunami_df['latitude'],
                          s=80, marker='*', color='gold', 
                          edgecolors='darkred', linewidth=1.5, alpha=0.7,
                          label='Tsunami Events',
                          transform=ccrs.PlateCarree(),
                          zorder=10)         
                
        # Plot earthquake points (color indicates magnitude, size indicates depth)
        if 'magnitude' in df.columns:
            if 'tsunami' in df.columns:
                non_tsunami_df = df[df['tsunami'] == 0]
                if len(non_tsunami_df) > 0:
                    scatter1 = ax.scatter(non_tsunami_df['longitude'], non_tsunami_df['latitude'],
                                         c=non_tsunami_df['magnitude'], 
                                         s=non_tsunami_df['depth']/10 if 'depth' in non_tsunami_df.columns else 50,
                                         alpha=0.7, cmap='viridis',  
                                         transform=ccrs.PlateCarree(),
                                         edgecolors='none',  
                                         linewidth=0,
                                         label='Earthquakes (No Tsunami)',
                                         zorder=5)
                
                tsunami_earthquakes = df[df['tsunami'] == 1]
                if len(tsunami_earthquakes) > 0:
                    scatter2 = ax.scatter(tsunami_earthquakes['longitude'], tsunami_earthquakes['latitude'],
                                         c=tsunami_earthquakes['magnitude'], 
                                         s=tsunami_earthquakes['depth']/10 if 'depth' in tsunami_earthquakes.columns else 50,
                                         alpha=0.9, cmap='Reds',  
                                         transform=ccrs.PlateCarree(),
                                         marker='s',  
                                         edgecolors='black', linewidth=1,
                                         label='Earthquakes (With Tsunami)',
                                         zorder=10)
            else:
                scatter = ax.scatter(df['longitude'], df['latitude'],
                                   c=df['magnitude'], 
                                   s=df['depth']/10 if 'depth' in df.columns else 50,
                                   alpha=0.6, cmap='viridis',
                                   transform=ccrs.PlateCarree(),
                                   edgecolors='black', linewidth=0.5,
                                   zorder=5)
        

        
        # Add colorbar
        if 'magnitude' in df.columns:
            cbar = plt.colorbar(scatter1 if 'tsunami' in df.columns and len(non_tsunami_df) > 0 else scatter, 
                               ax=ax, orientation='vertical', pad=0.05, shrink=0.7)
            cbar.set_label('Magnitude', fontsize=12)
        
        # Add grid
        gl = ax.gridlines(draw_labels=True, linewidth=0.5, color='gray', 
                         alpha=0.5, linestyle='--')
        gl.top_labels = False
        gl.right_labels = False
        
        # Add legend
        ax.legend(loc='upper right', fontsize=10, framealpha=0.9)
        
        plt.title('Earthquake Distribution with Tsunami Events Highlighted', 
                 fontsize=18, fontweight='bold', pad=20)
        plt.tight_layout()
        plt.show()
        
    except ImportError:
        print("Cartopy not available.")

# ==================== 9. Time Trend Analysis ====================
print("\n" + "="*60)
print("9. Time Trend Analysis")
print("="*60)

time_features = [col for col in ['Year', 'Month'] if col in df.columns]

if time_features:
    fig, axes = plt.subplots(1, len(time_features), figsize=(15, 5))
    if len(time_features) == 1:
        axes = [axes]
    
    for idx, time_feature in enumerate(time_features):
        # Statistics by time period
        time_stats = df.groupby(time_feature).agg({
            'magnitude': 'count',
            'tsunami': lambda x: (x == 1).sum() if 'tsunami' in df.columns else 0
        }).reset_index()
        time_stats.columns = [time_feature, 'Earthquake Count', 'Tsunami Count']
        
        ax = axes[idx]
        ax2 = ax.twinx()
        
        # Bar chart for earthquake count
        bars = ax.bar(time_stats[time_feature], time_stats['Earthquake Count'], 
                     color='skyblue', alpha=0.7, label='Earthquake Count')
        ax.set_xlabel(time_feature)
        ax.set_ylabel('Earthquake Count', color='skyblue')
        ax.tick_params(axis='y', labelcolor='skyblue')
        
        # Line chart for tsunami count
        if 'Tsunami Count' in time_stats.columns and time_stats['Tsunami Count'].sum() > 0:
            line = ax2.plot(time_stats[time_feature], time_stats['Tsunami Count'], 
                           color='red', marker='o', linewidth=2, label='Tsunami Count')
            ax2.set_ylabel('Tsunami Count', color='red')
            ax2.tick_params(axis='y', labelcolor='red')
        
        ax.set_title(f'{time_feature} Trend Analysis', fontsize=14, fontweight='bold')
        
        # Add legend
        lines_labels = [ax.get_legend_handles_labels() for ax in [ax, ax2]]
        lines, labels = [sum(lol, []) for lol in zip(*lines_labels)]
        ax.legend(lines, labels, loc='upper left')
    
    plt.tight_layout()
    plt.show()

# ==================== 10. Multivariate Relationship Analysis ====================
print("\n" + "="*60)
print("10. Multivariate Relationship Scatter Matrix")
print("="*60)

# Select most important features for analysis
important_features = ['magnitude', 'depth', 'sig', 'gap']
important_features = [f for f in important_features if f in df.columns]

if len(important_features) >= 2:
    # Color by tsunami if available
    if 'tsunami' in df.columns and df['tsunami'].nunique() > 1:
        pairplot_df = df[important_features + ['tsunami']].copy()
        pairplot_df['tsunami'] = pairplot_df['tsunami'].map({0: 'No Tsunami', 1: 'Tsunami'})
        hue_col = 'tsunami'
    else:
        pairplot_df = df[important_features]
        hue_col = None
    
    # Create scatter matrix
    g = sns.pairplot(pairplot_df, hue=hue_col, diag_kind='kde', 
                     plot_kws={'alpha': 0.6, 's': 50}, 
                     diag_kws={'alpha': 0.6, 'fill': True},
                     palette='Set2' if hue_col else None,
                     corner=True)
    
    if hue_col:
        g._legend.set_title('Tsunami Status')
    
    plt.suptitle('Important Feature Relationships Scatter Matrix', y=1.02, fontsize=16, fontweight='bold')
    plt.tight_layout()
    plt.show()

# ==================== 11. Advanced Analysis: Magnitude vs Depth Relationship ====================
print("\n" + "="*60)
print("11. Magnitude vs Depth Relationship Analysis")
print("="*60)

if all(col in df.columns for col in ['magnitude', 'depth']):
    plt.figure(figsize=(12, 8))
    
    # Color by tsunami if available
    if 'tsunami' in df.columns and df['tsunami'].nunique() > 1:
        scatter = plt.scatter(df['magnitude'], df['depth'], 
                             c=df['tsunami'], cmap='coolwarm', 
                             s=100, alpha=0.7, edgecolors='black', linewidth=0.5)
        plt.colorbar(scatter, label='Tsunami (0=No, 1=Yes)')
    else:
        plt.scatter(df['magnitude'], df['depth'], 
                   c='blue', s=100, alpha=0.7, edgecolors='black', linewidth=0.5)
    
    # Add regression line
    z = np.polyfit(df['magnitude'], df['depth'], 1)
    p = np.poly1d(z)
    plt.plot(df['magnitude'], p(df['magnitude']), "r--", alpha=0.8, linewidth=2,
             label=f'Regression Line: y = {z[0]:.2f}x + {z[1]:.2f}')
    
    plt.xlabel('Magnitude', fontsize=12)
    plt.ylabel('Depth (km)', fontsize=12)
    plt.title('Magnitude vs Depth Relationship', fontsize=16, fontweight='bold')
    plt.grid(True, alpha=0.3)
    plt.legend()
    
    # Calculate correlation coefficient
    correlation = df['magnitude'].corr(df['depth'])
    plt.text(0.02, 0.98, f'Correlation: {correlation:.3f}',
             transform=plt.gca().transAxes, fontsize=12,
             verticalalignment='top',
             bbox=dict(boxstyle='round', facecolor='wheat', alpha=0.8))
    
    plt.tight_layout()
    plt.show()

