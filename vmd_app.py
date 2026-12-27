# pip install streamlit vmdpy numpy matplotlib pandas
import streamlit as st
import pandas as pd
import numpy as np
import matplotlib.pyplot as plt
from vmdpy import VMD

st.set_page_config(page_title="VMD Schwingungsanalyse", layout="wide")
st.title("📈 Variational Mode Decomposition (VMD) für Vibrationen")

st.sidebar.header("1. Parameter-Einstellung")
uploaded_file = st.sidebar.file_uploader("Laden Sie Ihre CSV-Datei hoch", type=["csv"])

k = st.sidebar.slider("Anzahl der Moden (K)", min_value=2, max_value=10, value=3)
alpha = st.sidebar.slider("Bandbreiten-Constraint (alpha)", min_value=100, max_value=5000, value=2000, step=100)
tau = st.sidebar.number_input("Zeit-Schritt (tau)", value=0.0, format="%f")
DC = st.sidebar.selectbox("DC-Anteil erzwingen (0=nein, 1=ja)", options=[0, 1], index=1)
init = st.sidebar.selectbox("Initialisierung Omega (1=Zentral)", options=[1, 2, 0], index=0)
tol = st.sidebar.scientific_input("Konvergenztoleranz (tol)", value=1e-7)

if uploaded_file is not None:
    try:
        df = pd.read_csv(uploaded_file)
        st.sidebar.success("Datei erfolgreich geladen!")
        
        col_name = st.selectbox("Wählen Sie die Spalte mit den Vibrationsdaten:", options=df.columns)
        signal = df[col_name].dropna().to_numpy()
        
        if st.button("VMD-Zerlegung starten"):
            with st.spinner("Berechne Zerlegung... Bitte warten..."):
                u, u_hat, omega = VMD(signal, alpha, tau, k, DC, init, tol)
                
            st.success("Berechnung abgeschlossen!")
            
            # Visualisierung
            fig, axes = plt.subplots(k + 1, 1, figsize=(12, 2 * (k + 1)), sharex=True)
            
            # Originalsignal plotten
            axes[0].plot(signal, color='black', alpha=0.7)
            axes[0].set_title("Originales Vibrationssignal")
            axes[0].grid(True)
            
            # Die einzelnen IMFs plotten
            for i in range(k):
                axes[i+1].plot(u[i, :], color=f"C{i}")
                axes[i+1].set_title(f"IMF {i+1}")
                axes[i+1].grid(True)
                
            plt.tight_layout()
            st.pyplot(fig)
            
            # Daten-Download der extrahierten Moden
            export_df = pd.DataFrame({f"IMF_{i+1}": u[i, :] for i in range(k)})
            csv_data = export_df.to_csv(index=False).encode('utf-8')
            st.download_button("Zerlegte Moden als CSV herunterladen", data=csv_data, file_name="vmd_imfs.csv", mime="text/csv")
            
    except Exception as e:
        st.error(f"Fehler beim Laden oder Verarbeiten der Datei: {e}")
else:
    st.info("Bitte laden Sie eine CSV-Datei über die linke Seitenleiste hoch, um zu beginnen.")
    st.markdown("""
    **Hinweis zum CSV-Format:**  
    Ihre CSV-Datei sollte mindestens eine Spalte mit den numerischen Messwerten der Vibrationen enthalten (ohne Text in den Datenzeilen).
    """)
