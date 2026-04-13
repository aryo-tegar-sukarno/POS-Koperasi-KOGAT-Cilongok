import mysql.connector
from mysql.connector import Error
from datetime import datetime
import logging

"""
================================================================================
SCRIPT ANALISIS SELISIH DATA MIGRASI
================================================================================
Menganalisis perbedaan nominal antara database source dan target
"""

# ================================================================================
# KONFIGURASI DATABASE
# ================================================================================
DB_CONFIG_SOURCE = {
    'host': 'localhost',
    'user': 'root',
    'password': '',
    'database': 'kop'
}

DB_CONFIG_TARGET = {
    'host': 'localhost',
    'user': 'root',
    'password': '',
    'database': 'kasir_koperasi'
}

# Filter tahun
FILTER_TAHUN = ['2024', '2025', '2026']

# ================================================================================
# SETUP LOGGING
# ================================================================================
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler(f'analisis_selisih_{datetime.now().strftime("%Y%m%d_%H%M%S")}.log', encoding='utf-8'),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)


def create_connection(config):
    """Membuat koneksi database"""
    try:
        conn = mysql.connector.connect(**config)
        logger.info(f"✓ Terhubung ke database: {config['database']}")
        return conn
    except Error as e:
        logger.error(f"✗ Koneksi gagal: {e}")
        return None


def analisis_total_penjualan():
    """Analisis total penjualan dari sumber dan target"""
    logger.info("\n" + "="*70)
    logger.info("ANALISIS TOTAL PENJUALAN (2024-2026)")
    logger.info("="*70)
    
    conn_source = create_connection(DB_CONFIG_SOURCE)
    conn_target = create_connection(DB_CONFIG_TARGET)
    
    if not conn_source or not conn_target:
        logger.error("Gagal koneksi database")
        return
    
    cursor_source = conn_source.cursor(dictionary=True)
    cursor_target = conn_target.cursor(dictionary=True)
    
    # Analisis source (kop)
    logger.info("\n--- ANALISIS SOURCE (kop) ---")
    cursor_source.execute("""
        SELECT 
            COUNT(*) as total_record,
            SUM(CAST(subtotal AS DECIMAL(15,2))) as total_subtotal,
            SUM(CAST(pot AS DECIMAL(15,2))) as total_potongan,
            SUM(CAST(subtotal AS DECIMAL(15,2)) - CAST(pot AS DECIMAL(15,2))) as total_bersih,
            SUM(CAST(jumlah AS DECIMAL(10,0))) as total_qty
        FROM jual_det jd
        INNER JOIN jual j ON jd.faktur = j.faktur
        WHERE YEAR(j.tanggal) IN (%s, %s, %s)
    """ % (FILTER_TAHUN[0], FILTER_TAHUN[1], FILTER_TAHUN[2]))
    
    source_data = cursor_source.fetchone()
    logger.info(f"Total record: {source_data['total_record']}")
    logger.info(f"Total subtotal: {source_data['total_subtotal']}")
    logger.info(f"Total potongan: {source_data['total_potongan']}")
    logger.info(f"Total bersih (subtotal - potongan): {source_data['total_bersih']}")
    logger.info(f"Total qty: {source_data['total_qty']}")
    
    # Analisis target (kasir_koperasi)
    logger.info("\n--- ANALISIS TARGET (kasir_koperasi) ---")
    cursor_target.execute("""
        SELECT 
            COUNT(*) as total_record,
            SUM(subtotal) as total_subtotal,
            SUM(diskon) as total_diskon,
            SUM(total) as total_bersih,
            SUM(jumlah) as total_qty
        FROM detail_penjualan dp
        INNER JOIN penjualan p ON dp.id_penjualan = p.id_penjualan
        WHERE YEAR(p.tanggal) IN (%s, %s, %s)
    """ % (FILTER_TAHUN[0], FILTER_TAHUN[1], FILTER_TAHUN[2]))
    
    target_data = cursor_target.fetchone()
    logger.info(f"Total record: {target_data['total_record']}")
    logger.info(f"Total subtotal: {target_data['total_subtotal']}")
    logger.info(f"Total diskon: {target_data['total_diskon']}")
    logger.info(f"Total bersih: {target_data['total_bersih']}")
    logger.info(f"Total qty: {target_data['total_qty']}")
    
    # Hitung selisih
    logger.info("\n--- ANALISIS SELISIH ---")
    selisih_record = source_data['total_record'] - target_data['total_record']
    selisih_nominal = (source_data['total_bersih'] or 0) - (target_data['total_bersih'] or 0)
    
    logger.info(f"Selisih record: {selisih_record}")
    logger.info(f"Selisih nominal (bersih): {selisih_nominal}")
    
    if selisih_record > 0:
        logger.warning(f"⚠ Ada {selisih_record} record yang tidak ter-migrasi!")
        
        # Cari record yang tidak ter-migrasi
        logger.info("\n--- CARI RECORD YANG TIDAK TER-MIGRASI ---")
        cursor_source.execute("""
            SELECT jd.faktur, jd.plu, jd.jumlah, jd.subtotal, jd.pot,
                   (CAST(jd.subtotal AS DECIMAL(15,2)) - CAST(jd.pot AS DECIMAL(15,2))) as bersih,
                   j.tanggal
            FROM jual_det jd
            INNER JOIN jual j ON jd.faktur = j.faktur
            WHERE YEAR(j.tanggal) IN (%s, %s, %s)
            ORDER BY jd.faktur, jd.plu
        """ % (FILTER_TAHUN[0], FILTER_TAHUN[1], FILTER_TAHUN[2]))
        
        source_records = cursor_source.fetchall()
        missing_count = 0
        total_missing_nominal = 0
        
        for rec in source_records:
            cursor_target.execute("""
                SELECT 1 FROM detail_penjualan dp
                INNER JOIN penjualan p ON dp.id_penjualan = p.id_penjualan
                WHERE p.faktur = %s
                  AND dp.kode_barang = %s
                  AND dp.jumlah = %s
                  AND dp.subtotal = %s
                  AND dp.diskon = %s
                LIMIT 1
            """, (rec['faktur'], rec['plu'], rec['jumlah'], rec['subtotal'], rec['pot']))
            
            if not cursor_target.fetchone():
                missing_count += 1
                bersih = rec['bersih'] or 0
                total_missing_nominal += bersih
                if missing_count <= 10:  # Show first 10
                    logger.warning(f"  Faktur: {rec['faktur']}, Kode: {rec['plu']}, Qty: {rec['jumlah']}, Bersih: {bersih}")
        
        logger.info(f"Total record yang hilang: {missing_count}")
        logger.info(f"Total nominal yang hilang: {total_missing_nominal}")
    
    cursor_source.close()
    cursor_target.close()
    conn_source.close()
    conn_target.close()


def cek_duplikasi_di_source():
    """Cek apakah ada duplikasi di source yang menyebabkan skip"""
    logger.info("\n" + "="*70)
    logger.info("CEK DUPLIKASI DI SOURCE")
    logger.info("="*70)
    
    conn_source = create_connection(DB_CONFIG_SOURCE)
    
    if not conn_source:
        logger.error("Gagal koneksi database")
        return
    
    cursor_source = conn_source.cursor(dictionary=True)
    
    cursor_source.execute("""
        SELECT 
            jd.faktur, jd.plu, CAST(jd.jumlah AS DECIMAL(10,0)) as jumlah,
            CAST(jd.subtotal AS DECIMAL(15,2)) as subtotal,
            CAST(jd.pot AS DECIMAL(15,2)) as pot,
            COUNT(*) as duplikat_count
        FROM jual_det jd
        INNER JOIN jual j ON jd.faktur = j.faktur
        WHERE YEAR(j.tanggal) IN (%s, %s, %s)
        GROUP BY jd.faktur, jd.plu, jumlah, subtotal, pot
        HAVING COUNT(*) > 1
    """ % (FILTER_TAHUN[0], FILTER_TAHUN[1], FILTER_TAHUN[2]))
    
    duplicates = cursor_source.fetchall()
    
    if duplicates:
        logger.warning(f"⚠ Ditemukan {len(duplicates)} kombinasi yang duplikat:")
        total_duplikat_nominal = 0
        for dup in duplicates:
            bersih = (dup['subtotal'] or 0) - (dup['pot'] or 0)
            nominal_dup = bersih * (dup['duplikat_count'] - 1)
            total_duplikat_nominal += nominal_dup
            logger.warning(f"  Faktur: {dup['faktur']}, Kode: {dup['plu']}, Qty: {dup['jumlah']}, Duplikat: {dup['duplikat_count']}, Nominal duplikat: {nominal_dup}")
        logger.warning(f"Total nominal duplikat: {total_duplikat_nominal}")
    else:
        logger.info("✓ Tidak ada duplikasi di source")
    
    cursor_source.close()
    conn_source.close()


def generate_sql_restore():
    """Generate SQL untuk restore data yang hilang"""
    logger.info("\n" + "="*70)
    logger.info("GENERATE SQL RESTORE")
    logger.info("="*70)
    
    conn_source = create_connection(DB_CONFIG_SOURCE)
    
    if not conn_source:
        logger.error("Gagal koneksi database")
        return
    
    cursor_source = conn_source.cursor(dictionary=True)
    
    # Ambil semua data dari source
    cursor_source.execute("""
        SELECT jd.faktur, jd.plu, jd.jumlah, jd.hbeli, jd.hjual,
               jd.subtotal, jd.pot, j.tanggal
        FROM jual_det jd
        INNER JOIN jual j ON jd.faktur = j.faktur
        WHERE YEAR(j.tanggal) IN (%s, %s, %s)
        ORDER BY jd.faktur, jd.plu
    """ % (FILTER_TAHUN[0], FILTER_TAHUN[1], FILTER_TAHUN[2]))
    
    all_records = cursor_source.fetchall()
    
    # Generate SQL restore file
    restore_file = f'restore_data_{datetime.now().strftime("%Y%m%d_%H%M%S")}.sql'
    
    with open(restore_file, 'w', encoding='utf-8') as f:
        f.write("-- SQL untuk restore data yang hilang\n")
        f.write("-- Jalankan script ini setelah menganalisis masalahnya\n\n")
        f.write(f"-- Total record source: {len(all_records)}\n\n")
        
        for rec in all_records:
            f.write(f"-- Faktur: {rec['faktur']}, Kode: {rec['plu']}\n")
            f.write(f"-- SELECT COUNT(*) FROM detail_penjualan WHERE faktur = '{rec['faktur']}' AND kode_barang = '{rec['plu']}';\n\n")
    
    logger.info(f"✓ SQL restore file dibuat: {restore_file}")
    cursor_source.close()
    conn_source.close()


if __name__ == "__main__":
    logger.info("MEMULAI ANALISIS SELISIH DATA")
    logger.info("="*70)
    
    analisis_total_penjualan()
    cek_duplikasi_di_source()
    generate_sql_restore()
    
    logger.info("\n✓ Analisis selesai")
