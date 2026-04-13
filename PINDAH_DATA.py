import mysql.connector
from mysql.connector import Error
from datetime import datetime
import logging
import sys

"""
================================================================================
SCRIPT MIGRASI DATA KOPERASI - LENGKAP (TAHUN 2024-2026)
================================================================================
Migrasi data dari database 'kop' ke 'kasir_koperasi'
FILTER: Hanya data tahun 2024, 2025, dan 2026

MODUL:
1. Migrasi Kategori & Barang (hp → barang, detail_barang)
2. Migrasi Stok (s_toko → detail_barang.stok)
3. Migrasi Member (member → customer)
4. Migrasi Pembelian (b_gen, b_det → pembelian, detail_pembelian) [2024-2026]
5. Migrasi Penjualan (jual → penjualan) [2024-2026]
6. Migrasi Detail Penjualan (jual_det → detail_penjualan) [2024-2026]
7. Migrasi Penjualan Kredit (jual_kred → penjualan) [SEMUA TAHUN]

CARA PENGGUNAAN:
1. Pastikan konfigurasi database sudah benar
2. Jalankan: python migrasi_koperasi_2024_2026.py
3. Pilih modul yang ingin dijalankan dari menu

================================================================================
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
# Set UTF-8 encoding for console output to handle special characters
if sys.platform.startswith('win'):
    # For Windows, use UTF-8 encoding
    import io
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8')

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler(f'migrasi_{datetime.now().strftime("%Y%m%d_%H%M%S")}.log', encoding='utf-8'),
        logging.StreamHandler(sys.stdout)
    ]
)
logger = logging.getLogger(__name__)


# ================================================================================
# HELPER FUNCTIONS
# ================================================================================
class DatabaseHelper:
    """Helper class untuk operasi database"""
    
    @staticmethod
    def create_connection(config):
        """Membuat koneksi database"""
        try:
            conn = mysql.connector.connect(**config)
            logger.info(f"✓ Terhubung ke database: {config['database']}")
            return conn
        except Error as e:
            logger.error(f"✗ Koneksi gagal ke {config['database']}: {e}")
            return None
    
    @staticmethod
    def convert_to_float(value):
        """Konversi nilai ke float (handle format koma Indonesia)"""
        if value is None or value == '':
            return 0.0
        try:
            if isinstance(value, (int, float)):
                return float(value)
            
            value_str = str(value).strip()
            if value_str == '':
                return 0.0
            
            # Hilangkan pemisah ribuan & ganti koma → titik
            value_str = value_str.replace('.', '').replace(',', '.')
            return float(value_str)
        except (ValueError, TypeError):
            logger.warning(f"⚠ Gagal konversi '{value}' ke float, gunakan 0.0")
            return 0.0


# ================================================================================
# MODUL 1: MIGRASI KATEGORI & BARANG
# ================================================================================
class MigrasiBarang:
    """Migrasi data barang dari hp ke barang & detail_barang"""
    
    def __init__(self, conn_source, conn_target):
        self.conn_source = conn_source
        self.conn_target = conn_target
    
    def transfer_kategori(self):
        """Transfer dan mapping kategori"""
        cursor_source = self.conn_source.cursor(dictionary=True)
        cursor_target = self.conn_target.cursor(dictionary=True)
        
        logger.info("\n" + "="*70)
        logger.info("MODUL 1A: MAPPING KATEGORI")
        logger.info("="*70)
        
        # Ambil kategori unik dari hp
        cursor_source.execute("""
            SELECT DISTINCT TRIM(kat) AS kat
            FROM hp
            WHERE kat IS NOT NULL AND TRIM(kat) != ''
        """)
        kategori_list = cursor_source.fetchall()
        
        # Get max id kategori
        cursor_target.execute("SELECT MAX(id_kategori) AS max_id FROM kategori")
        max_id = cursor_target.fetchone()['max_id'] or 0
        next_id = max_id + 1
        
        kategori_map = {}
        
        for k in kategori_list:
            nama = k['kat']
            
            # Cek apakah kategori sudah ada
            cursor_target.execute(
                "SELECT id_kategori FROM kategori WHERE nama_kategori=%s",
                (f"Kategori {nama}",)
            )
            existing = cursor_target.fetchone()
            
            if existing:
                kategori_map[nama] = existing['id_kategori']
                continue
            
            # Insert kategori baru
            kode_kategori = f"KAT{next_id:04d}"
            cursor_target.execute("""
                INSERT INTO kategori (id_kategori, kode_kategori, nama_kategori)
                VALUES (%s,%s,%s)
            """, (next_id, kode_kategori, f"Kategori {nama}"))
            
            self.conn_target.commit()
            kategori_map[nama] = next_id
            next_id += 1
        
        logger.info(f"✓ Total kategori dimapping: {len(kategori_map)}")
        return kategori_map
    
    def transfer_barang(self, kategori_map):
        """Transfer barang dari hp ke barang & detail_barang"""
        cursor_source = self.conn_source.cursor(dictionary=True)
        cursor_target = self.conn_target.cursor(dictionary=True)
        
        logger.info("\n" + "="*70)
        logger.info("MODUL 1B: TRANSFER BARANG")
        logger.info("="*70)
        
        # Ambil data barang
        cursor_source.execute("""
            SELECT kode, barcode, nama, kat, satuan, hbeli, mar1, hjual1
            FROM hp
        """)
        rows = cursor_source.fetchall()
        
        sukses = gagal = skip = duplikat_barcode = 0
        
        for r in rows:
            try:
                # Cek kode barang
                cursor_target.execute(
                    "SELECT id_barang FROM barang WHERE kode_barang=%s",
                    (r['kode'],)
                )
                if cursor_target.fetchone():
                    skip += 1
                    continue
                
                # Normalisasi barcode
                barcode = r['barcode']
                if barcode is not None:
                    barcode = str(barcode).strip()
                    if barcode == "":
                        barcode = None
                
                # Cek duplikat barcode
                if barcode:
                    cursor_target.execute(
                        "SELECT 1 FROM barang WHERE barcode=%s",
                        (barcode,)
                    )
                    if cursor_target.fetchone():
                        barcode = None
                        duplikat_barcode += 1
                
                # Map kategori
                id_kategori = None
                if r['kat']:
                    id_kategori = kategori_map.get(str(r['kat']).strip())
                
                # Insert barang
                cursor_target.execute("""
                    INSERT INTO barang
                    (kode_barang, barcode, nama_barang, id_kategori, satuan)
                    VALUES (%s,%s,%s,%s,%s)
                """, (r['kode'], barcode, r['nama'], id_kategori, r['satuan']))
                
                id_barang = cursor_target.lastrowid
                
                # Insert detail barang
                cursor_target.execute("""
                    INSERT INTO detail_barang
                    (id_barang, kode_barang, harga_beli, margin, harga_jual)
                    VALUES (%s,%s,%s,%s,%s)
                """, (
                    id_barang,
                    r['kode'],
                    r['hbeli'] or 0,
                    r['mar1'] or 0,
                    r['hjual1'] or 0
                ))
                
                self.conn_target.commit()
                sukses += 1
                
            except Error as e:
                self.conn_target.rollback()
                gagal += 1
                logger.error(f"✗ Gagal: {r['nama']} → {e}")
        
        logger.info(f"""
✓ Barang berhasil      : {sukses}
⊘ Skip (kode sama)     : {skip}
⚠ Barcode duplikat     : {duplikat_barcode}
✗ Gagal                : {gagal}
        """)
        
        return sukses, gagal, skip
    
    def run(self):
        """Jalankan migrasi kategori & barang"""
        kategori_map = self.transfer_kategori()
        self.transfer_barang(kategori_map)


# ================================================================================
# MODUL 2: MIGRASI STOK
# ================================================================================
class MigrasiStok:
    """Migrasi stok dari s_toko ke detail_barang"""
    
    def __init__(self, conn_source, conn_target):
        self.conn_source = conn_source
        self.conn_target = conn_target
    
    def get_stok_data(self):
        """Ambil data stok dari s_toko"""
        cursor = self.conn_source.cursor(dictionary=True)
        query = """
            SELECT 
                hp.kode, 
                hp.nama, 
                SUM(s_toko.jumlah) AS stok,
                hp.satuan 
            FROM s_toko, hp 
            WHERE hp.kode = s_toko.kode 
            GROUP BY hp.kode, hp.nama, hp.satuan
            HAVING SUM(s_toko.jumlah) > 0
            ORDER BY hp.kode ASC
        """
        cursor.execute(query)
        data = cursor.fetchall()
        cursor.close()
        logger.info(f"✓ Data stok dari s_toko: {len(data)} item (stok > 0)")
        return data
    
    def run(self):
        """Jalankan migrasi stok"""
        logger.info("\n" + "="*70)
        logger.info("MODUL 2: TRANSFER STOK")
        logger.info("="*70)
        
        stok_data = self.get_stok_data()
        
        if not stok_data:
            logger.warning("⚠ Tidak ada data stok untuk ditransfer")
            return
        
        cursor = self.conn_target.cursor()
        sukses = tidak_ditemukan = 0
        
        for item in stok_data:
            kode = item['kode']
            stok = item['stok']
            
            # Update stok
            cursor.execute("""
                UPDATE detail_barang
                SET stok = %s
                WHERE kode_barang = %s
            """, (stok, kode))
            
            if cursor.rowcount > 0:
                sukses += 1
            else:
                tidak_ditemukan += 1
                logger.warning(f"⚠ {kode} tidak ditemukan di detail_barang")
        
        self.conn_target.commit()
        cursor.close()
        
        logger.info(f"""
✓ Berhasil diupdate      : {sukses}
⚠ Tidak ditemukan        : {tidak_ditemukan}
        """)


# ================================================================================
# MODUL 3: MIGRASI MEMBER
# ================================================================================
class MigrasiMember:
    """Migrasi member dari member ke customer"""
    
    def __init__(self, conn_source, conn_target):
        self.conn_source = conn_source
        self.conn_target = conn_target
    
    def run(self):
        """Jalankan migrasi member"""
        logger.info("\n" + "="*70)
        logger.info("MODUL 3: TRANSFER MEMBER")
        logger.info("="*70)
        
        cursor_source = self.conn_source.cursor(dictionary=True)
        cursor_target = self.conn_target.cursor()
        
        # Ambil data member
        cursor_source.execute("SELECT no, na, al FROM member")
        data = cursor_source.fetchall()
        
        logger.info(f"✓ Data member: {len(data)} record")
        
        sukses = gagal = 0
        
        query = """
            INSERT INTO customer (no_anggota, nama_customer, alamat)
            VALUES (%s, %s, %s)
            ON DUPLICATE KEY UPDATE
                nama_customer = VALUES(nama_customer),
                alamat = VALUES(alamat)
        """
        
        for row in data:
            try:
                cursor_target.execute(query, (row['no'], row['na'], row['al']))
                sukses += 1
            except Error as e:
                logger.error(f"✗ Error insert no: {row['no']} - {e}")
                gagal += 1
        
        self.conn_target.commit()
        cursor_source.close()
        cursor_target.close()
        
        logger.info(f"""
✓ Berhasil              : {sukses}
✗ Gagal                 : {gagal}
        """)


# ================================================================================
# MODUL 4: MIGRASI PEMBELIAN (FILTER 2024-2026)
# ================================================================================
class MigrasiPembelian:
    """Migrasi data pembelian dari b_gen & b_det (tahun 2024-2026)"""
    
    def __init__(self, conn_source, conn_target):
        self.conn_source = conn_source
        self.conn_target = conn_target
    
    def get_kategori_mapping(self):
        """Get mapping kategori"""
        cursor = self.conn_target.cursor(dictionary=True)
        cursor.execute("SELECT id_kategori, nama_kategori FROM kategori")
        rows = cursor.fetchall()
        cursor.close()
        
        kategori_map = {
            row['nama_kategori'].strip().upper(): row['id_kategori']
            for row in rows
        }
        
        if not kategori_map:
            kategori_map = {'LAINNYA': 1}
        
        return kategori_map
    
    def get_or_create_pembelian(self, faktur):
        """Get atau create pembelian"""
        cursor = self.conn_target.cursor(dictionary=True)
        
        # Cek apakah pembelian sudah ada
        cursor.execute("SELECT id_pembelian FROM pembelian WHERE faktur = %s", (faktur,))
        result = cursor.fetchone()
        
        if result:
            cursor.close()
            return result['id_pembelian']
        
        # Ambil data dari b_gen
        cursor_source = self.conn_source.cursor(dictionary=True)
        cursor_source.execute("""
            SELECT tgl, total, bayar, supp 
            FROM b_gen 
            WHERE faktur = %s
        """, (faktur,))
        gen = cursor_source.fetchone()
        cursor_source.close()
        
        tanggal = gen['tgl'] if gen and gen['tgl'] else datetime.now()
        total_harga = DatabaseHelper.convert_to_float(gen['total']) if gen else 0
        total_bayar = DatabaseHelper.convert_to_float(gen['bayar']) if gen else 0
        
        # Insert pembelian
        cursor.execute("""
            INSERT INTO pembelian
            (faktur, tanggal, total_harga, total_bayar, total_item)
            VALUES (%s,%s,%s,%s,0)
        """, (faktur, tanggal, total_harga, total_bayar))
        
        self.conn_target.commit()
        id_pembelian = cursor.lastrowid
        cursor.close()
        
        return id_pembelian
    
    def get_or_create_barang_detail(self, kode, nama, satuan, harga_beli, margin, harga_jual, id_kategori):
        """Get atau create barang & detail_barang"""
        cursor = self.conn_target.cursor(dictionary=True)
        
        # Cek barang
        cursor.execute("SELECT id_barang FROM barang WHERE kode_barang=%s", (kode,))
        barang = cursor.fetchone()
        
        if barang:
            id_barang = barang['id_barang']
        else:
            # Insert barang
            cursor.execute("""
                INSERT INTO barang (kode_barang, nama_barang, id_kategori, satuan)
                VALUES (%s,%s,%s,%s)
            """, (kode, nama, id_kategori, satuan))
            id_barang = cursor.lastrowid
        
        # Cek detail_barang
        cursor.execute("""
            SELECT id_detail FROM detail_barang
            WHERE id_barang=%s AND harga_beli=%s
        """, (id_barang, harga_beli))
        detail = cursor.fetchone()
        
        if detail:
            cursor.close()
            return detail['id_detail']
        
        # Insert detail_barang
        cursor.execute("""
            INSERT INTO detail_barang
            (id_barang, kode_barang, harga_beli, margin, harga_jual, stok)
            VALUES (%s,%s,%s,%s,%s,0)
        """, (id_barang, kode, harga_beli, margin, harga_jual))
        
        self.conn_target.commit()
        id_detail = cursor.lastrowid
        cursor.close()
        
        return id_detail
    
    def run(self):
        """Jalankan migrasi pembelian"""
        logger.info("\n" + "="*70)
        logger.info("MODUL 4: TRANSFER PEMBELIAN (2024-2026)")
        logger.info("="*70)
        
        kategori_map = self.get_kategori_mapping()
        
        # Ambil data b_det dengan filter tahun dari b_gen
        cursor_source = self.conn_source.cursor(dictionary=True)
        cursor_source.execute("""
            SELECT bd.faktur, bd.kode, bd.nama, bd.kat, bd.jum, bd.satuan, 
                   bd.hbeli, bd.mar1, bd.hjual1
            FROM b_det bd
            INNER JOIN b_gen bg ON bd.faktur = bg.faktur
            WHERE YEAR(bg.tgl) IN (%s, %s, %s)
        """ % (FILTER_TAHUN[0], FILTER_TAHUN[1], FILTER_TAHUN[2]))
        rows = cursor_source.fetchall()
        cursor_source.close()
        
        logger.info(f"✓ Data b_det (2024-2026): {len(rows)} record")
        
        sukses = gagal = skip = 0
        
        insert_sql = """
            INSERT INTO detail_pembelian
            (id_pembelian, faktur, id_detail, kode_barang,
             nama_barang, id_kategori, jumlah, satuan,
             harga_beli, margin, harga_jual, dibuat_pada)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        """
        
        for i, r in enumerate(rows, 1):
            try:
                # Get pembelian
                id_pembelian = self.get_or_create_pembelian(r['faktur'])
                
                # Map kategori
                kategori = (r['kat'] or 'LAINNYA').strip().upper()
                id_kategori = kategori_map.get(kategori, list(kategori_map.values())[0])
                
                # Konversi nilai
                jumlah = int(DatabaseHelper.convert_to_float(r['jum']))
                harga_beli = DatabaseHelper.convert_to_float(r['hbeli'])
                margin = DatabaseHelper.convert_to_float(r['mar1'])
                harga_jual = DatabaseHelper.convert_to_float(r['hjual1'])
                
                # Get detail barang
                id_detail = self.get_or_create_barang_detail(
                    r['kode'], r['nama'], r['satuan'],
                    harga_beli, margin, harga_jual, id_kategori
                )
                
                # Insert detail pembelian (tanpa pengecekan duplikasi - allow all)
                cursor = self.conn_target.cursor()
                cursor.execute(insert_sql, (
                    id_pembelian, r['faktur'], id_detail,
                    r['kode'], r['nama'], id_kategori,
                    jumlah, r['satuan'],
                    harga_beli, margin, harga_jual,
                    datetime.now()
                ))
                cursor.close()
                sukses += 1
                
                if i % 100 == 0:
                    self.conn_target.commit()
                    logger.info(f"Progress: {i}/{len(rows)}")
                
            except Exception as e:
                logger.error(f"✗ Error {r['faktur']} - {r['kode']}: {e}")
                gagal += 1
        
        self.conn_target.commit()
        
        logger.info(f"""
✓ Berhasil              : {sukses}
⊘ Skip (duplikat)       : {skip}
✗ Gagal                 : {gagal}
        """)


# ================================================================================
# MODUL 5: MIGRASI PENJUALAN (FILTER 2024-2026)
# ================================================================================
class MigrasiPenjualan:
    """Migrasi penjualan dari jual ke penjualan (tahun 2024-2026)"""
    
    def __init__(self, conn_source, conn_target):
        self.conn_source = conn_source
        self.conn_target = conn_target
    
    def run(self):
        """Jalankan migrasi penjualan"""
        logger.info("\n" + "="*70)
        logger.info("MODUL 5: TRANSFER PENJUALAN (2024-2026)")
        logger.info("="*70)
        
        cursor_source = self.conn_source.cursor(dictionary=True)
        cursor_target = self.conn_target.cursor()
        
        # Ambil data jual dengan filter tahun 2024-2026
        cursor_source.execute("""
            SELECT faktur, tanggal, total_item, total, 
                   k_pet, no_ang, bayar, kembali, tot_pot
            FROM jual
            WHERE YEAR(tanggal) IN (%s, %s, %s)
            ORDER BY tanggal ASC
        """ % (FILTER_TAHUN[0], FILTER_TAHUN[1], FILTER_TAHUN[2]))
        rows = cursor_source.fetchall()
        
        logger.info(f"✓ Data jual (2024-2026): {len(rows)} record")
        
        sukses = gagal = skip = 0
        
        # Disable FK check sementara
        cursor_target.execute("SET FOREIGN_KEY_CHECKS=0")
        
        query = """
            INSERT INTO penjualan 
            (faktur, tanggal, total_item, total_harga, 
             id_petugas, no_anggota, uang_dibayar, kembalian, vouchers)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
        """
        
        for row in rows:
            try:
                cursor_target.execute(
                    "SELECT 1 FROM penjualan WHERE faktur = %s LIMIT 1",
                    (row['faktur'],)
                )
                if cursor_target.fetchone():
                    skip += 1
                    continue

                values = (
                    row['faktur'],
                    row['tanggal'],
                    row['total_item'],
                    row['total'],
                    row['k_pet'] if row['k_pet'] else None,
                    row['no_ang'] if row['no_ang'] else None,
                    row['bayar'] if row['bayar'] else None,
                    row['kembali'] if row['kembali'] else None,
                    row['tot_pot'] if row['tot_pot'] else 0
                )
                cursor_target.execute(query, values)
                sukses += 1
                
            except Error as e:
                logger.error(f"✗ Error faktur {row['faktur']}: {e}")
                gagal += 1
        
        self.conn_target.commit()
        cursor_target.execute("SET FOREIGN_KEY_CHECKS=1")
        
        cursor_source.close()
        cursor_target.close()
        
        logger.info(f"""
✓ Berhasil              : {sukses}
⊘ Skip (duplikat)       : {skip}
✗ Gagal                 : {gagal}
        """)


# ================================================================================
# MODUL 6: MIGRASI DETAIL PENJUALAN (FILTER 2024-2026)
# ================================================================================
class MigrasiDetailPenjualan:
    """Migrasi detail penjualan dari jual_det ke detail_penjualan (tahun 2024-2026)"""
    
    def __init__(self, conn_source, conn_target):
        self.conn_source = conn_source
        self.conn_target = conn_target
        self.faktur_mapping = {}
    
    def get_or_create_penjualan(self, faktur, tanggal=None):
        """Get atau create penjualan"""
        if faktur in self.faktur_mapping:
            return self.faktur_mapping[faktur]
        
        cursor = self.conn_target.cursor(dictionary=True)
        
        # Cek penjualan
        cursor.execute("SELECT id_penjualan, tanggal FROM penjualan WHERE faktur = %s", (faktur,))
        result = cursor.fetchone()
        
        if result:
            self.faktur_mapping[faktur] = (result['id_penjualan'], result['tanggal'])
            cursor.close()
            return result['id_penjualan'], result['tanggal']
        
        # Buat penjualan baru
        if tanggal:
            cursor.execute("""
                INSERT INTO penjualan (faktur, tanggal, total_item, total_harga) 
                VALUES (%s, %s, 0, 0.00)
            """, (faktur, tanggal))
            tanggal_penjualan = tanggal
        else:
            cursor.execute("""
                INSERT INTO penjualan (faktur, tanggal, total_item, total_harga) 
                VALUES (%s, CURRENT_TIMESTAMP, 0, 0.00)
            """, (faktur,))
            cursor.execute("SELECT tanggal FROM penjualan WHERE id_penjualan = %s", (cursor.lastrowid,))
            tanggal_penjualan = cursor.fetchone()['tanggal']
        
        self.conn_target.commit()
        id_penjualan = cursor.lastrowid
        cursor.close()
        
        self.faktur_mapping[faktur] = (id_penjualan, tanggal_penjualan)
        return id_penjualan, tanggal_penjualan
    
    def run(self):
        """Jalankan migrasi detail penjualan"""
        logger.info("\n" + "="*70)
        logger.info("MODUL 6: TRANSFER DETAIL PENJUALAN (2024-2026)")
        logger.info("="*70)
        
        cursor_source = self.conn_source.cursor(dictionary=True)
        
        # Ambil data jual_det dengan tanggal dan filter tahun 2024-2026
        cursor_source.execute("""
            SELECT jd.faktur, jd.plu, jd.jumlah, jd.hbeli, jd.hjual,
                   jd.subtotal, jd.pot, j.tanggal
            FROM jual_det jd
            INNER JOIN jual j ON jd.faktur = j.faktur
            WHERE YEAR(j.tanggal) IN (%s, %s, %s)
            ORDER BY jd.faktur, jd.plu
        """ % (FILTER_TAHUN[0], FILTER_TAHUN[1], FILTER_TAHUN[2]))
        rows = cursor_source.fetchall()
        cursor_source.close()
        
        logger.info(f"✓ Data jual_det (2024-2026): {len(rows)} record")
        
        # Disable FK check
        cursor = self.conn_target.cursor()
        cursor.execute("SET FOREIGN_KEY_CHECKS = 0")
        cursor.close()
        
        sukses = gagal = skip = 0
        
        query = """
            INSERT INTO detail_penjualan 
            (id_penjualan, faktur, kode_barang, jumlah, 
             subtotal, diskon, total, harga_beli, harga_jual, dibuat_pada)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """
        
        for idx, record in enumerate(rows, 1):
            try:
                faktur = record['faktur']
                tanggal = record.get('tanggal')
                
                # Get penjualan
                id_penjualan, tanggal_penjualan = self.get_or_create_penjualan(faktur, tanggal)
                
                # Konversi nilai
                subtotal = DatabaseHelper.convert_to_float(record['subtotal'])
                potongan = DatabaseHelper.convert_to_float(record['pot'])
                jumlah = DatabaseHelper.convert_to_float(record['jumlah'])
                hbeli = DatabaseHelper.convert_to_float(record['hbeli'])
                hjual = DatabaseHelper.convert_to_float(record['hjual'])
                total = subtotal - potongan
                
                kode_barang = record.get('plu', '') or ''
                
                # Insert detail penjualan (tanpa pengecekan duplikasi - allow all)
                cursor = self.conn_target.cursor()
                cursor.execute(query, (
                    id_penjualan, faktur, str(kode_barang), jumlah,
                    subtotal, potongan, total, hbeli, hjual, tanggal_penjualan
                ))
                cursor.close()
                sukses += 1
                
                if idx % 100 == 0:
                    self.conn_target.commit()
                    logger.info(f"Progress: {idx}/{len(rows)}")
                
            except Error as e:
                logger.error(f"✗ Error faktur {record.get('faktur')}: {e}")
                gagal += 1
        
        self.conn_target.commit()
        
        # Update totals
        logger.info("Update total penjualan...")
        cursor = self.conn_target.cursor()
        cursor.execute("""
            UPDATE penjualan p
            SET 
                p.total_item = (
                    SELECT COALESCE(SUM(d.jumlah), 0) 
                    FROM detail_penjualan d 
                    WHERE d.id_penjualan = p.id_penjualan
                ),
                p.total_harga = (
                    SELECT COALESCE(SUM(d.total), 0.00) 
                    FROM detail_penjualan d 
                    WHERE d.id_penjualan = p.id_penjualan
                )
            WHERE p.id_penjualan IN (
                SELECT DISTINCT id_penjualan FROM detail_penjualan
            )
        """)
        self.conn_target.commit()
        
        # Enable FK check
        cursor.execute("SET FOREIGN_KEY_CHECKS = 1")
        cursor.close()
        
        logger.info(f"""
✓ Berhasil              : {sukses}
⊘ Skip (duplikat)       : {skip}
✗ Gagal                 : {gagal}
✓ Faktur unik           : {len(self.faktur_mapping)}
        """)


# ================================================================================
# MODUL 7: MIGRASI PENJUALAN KREDIT (SEMUA TAHUN)
# ================================================================================
class MigrasiPenjualanKredit:
    """Migrasi penjualan kredit dari jual_kred ke penjualan"""
    
    def __init__(self, conn_source, conn_target):
        self.conn_source = conn_source
        self.conn_target = conn_target
    
    def run(self):
        """Jalankan migrasi penjualan kredit"""
        logger.info("\n" + "="*70)
        logger.info("MODUL 7: TRANSFER PENJUALAN KREDIT (SEMUA TAHUN)")
        logger.info("="*70)
        
        cursor_source = self.conn_source.cursor(dictionary=True)
        cursor_target = self.conn_target.cursor()
        
        # Ambil data jual_kred (filter 2024-2026)
        cursor_source.execute("""
            SELECT faktur, tgl, no_ang, pokok, bunga
            FROM jual_kred
            WHERE YEAR(tgl) IN (%s, %s, %s)
            ORDER BY tgl ASC
        """ % (FILTER_TAHUN[0], FILTER_TAHUN[1], FILTER_TAHUN[2]))
        rows = cursor_source.fetchall()
        
        logger.info(f"✓ Data jual_kred: {len(rows)} record")
        
        sukses = gagal = diupdate = 0
        
        # Disable FK check sementara
        cursor_target.execute("SET FOREIGN_KEY_CHECKS=0")
        
        for row in rows:
            try:
                faktur = row['faktur']
                tanggal = row['tgl'] if row['tgl'] else datetime.now()
                no_anggota = row['no_ang']
                pokok = DatabaseHelper.convert_to_float(row['pokok']) if row['pokok'] else 0
                bunga = DatabaseHelper.convert_to_float(row['bunga']) if row['bunga'] else 0
                total_harga = pokok
                
                # Cek apakah faktur sudah ada
                cursor_target.execute("SELECT id_penjualan FROM penjualan WHERE faktur = %s", (faktur,))
                existing = cursor_target.fetchone()
                
                if existing:
                    # UPDATE metode pembayaran menjadi Kredit dan update total_harga
                    cursor_target.execute("""
                        UPDATE penjualan 
                        SET metode_pembayaran = %s,
                            total_harga = %s
                        WHERE faktur = %s
                    """, ('Kredit', total_harga, faktur))
                    
                    diupdate += 1
                    logger.info(f"✓ Update faktur ke Kredit: {faktur} (Total: {total_harga})")
                    continue
                
                # Insert penjualan kredit baru
                cursor_target.execute("""
                    INSERT INTO penjualan 
                    (faktur, tanggal, no_anggota, metode_pembayaran, 
                     total_item, total_harga, 
                     uang_dibayar, kembalian)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                """, (faktur, tanggal, no_anggota, 'Kredit', 
                      0, total_harga, 
                      0, 0))
                
                sukses += 1
                logger.info(f"✓ Insert faktur baru: {faktur} (Total: {total_harga})")
                
            except Exception as e:
                gagal += 1
                logger.error(f"✗ Gagal proses faktur {row['faktur']}: {str(e)}")
                continue
        
        self.conn_target.commit()
        cursor_target.execute("SET FOREIGN_KEY_CHECKS=1")
        
        cursor_source.close()
        cursor_target.close()
        
        logger.info(f"""
✓ Insert baru           : {sukses}
✓ Update Kredit         : {diupdate}
✗ Gagal                 : {gagal}
        """)


# ================================================================================
# MAIN PROGRAM
# ================================================================================
def print_menu():
    """Tampilkan menu utama"""
    print("\n" + "="*70)
    print("MIGRASI DATA KOPERASI - MENU UTAMA")
    print("="*70)
    print("1. Migrasi Kategori & Barang (hp → barang, detail_barang)")
    print("2. Migrasi Stok (s_toko → detail_barang.stok)")
    print("3. Migrasi Member (member → customer)")
    print("4. Migrasi Pembelian 2024-2026 (b_gen, b_det → pembelian)")
    print("5. Migrasi Penjualan 2024-2026 (jual → penjualan)")
    print("6. Migrasi Detail Penjualan 2024-2026 (jual_det → detail_penjualan)")
    print("7. Migrasi Penjualan Kredit - SEMUA TAHUN (jual_kred → penjualan)")
    print("8. Jalankan Semua Migrasi (Urutan 1→2→3→4→5→6→7)")
    print("0. Keluar")
    print("="*70)


def main():
    """Fungsi utama"""
    logger.info("="*70)
    logger.info("PROGRAM MIGRASI DATA KOPERASI (TAHUN 2024-2026)")
    logger.info("="*70)
    
    # Koneksi database
    conn_source = DatabaseHelper.create_connection(DB_CONFIG_SOURCE)
    conn_target = DatabaseHelper.create_connection(DB_CONFIG_TARGET)
    
    if not conn_source or not conn_target:
        logger.error("Gagal koneksi database!")
        sys.exit(1)
    
    while True:
        print_menu()
        pilihan = input("\nPilih menu (0-8): ").strip()
        
        try:
            if pilihan == '1':
                modul = MigrasiBarang(conn_source, conn_target)
                modul.run()
            
            elif pilihan == '2':
                modul = MigrasiStok(conn_source, conn_target)
                modul.run()
            
            elif pilihan == '3':
                modul = MigrasiMember(conn_source, conn_target)
                modul.run()
            
            elif pilihan == '4':
                modul = MigrasiPembelian(conn_source, conn_target)
                modul.run()
            
            elif pilihan == '5':
                modul = MigrasiPenjualan(conn_source, conn_target)
                modul.run()
            
            elif pilihan == '6':
                modul = MigrasiDetailPenjualan(conn_source, conn_target)
                modul.run()
            
            elif pilihan == '7':
                modul = MigrasiPenjualanKredit(conn_source, conn_target)
                modul.run()
            
            elif pilihan == '8':
                konfirmasi = input("\n⚠ Jalankan SEMUA migrasi? (yes/no): ").strip().lower()
                if konfirmasi == 'yes':
                    logger.info("\n🚀 MEMULAI MIGRASI LENGKAP (2024-2026 + KREDIT)...")
                    
                    # Urutan migrasi
                    MigrasiBarang(conn_source, conn_target).run()
                    MigrasiStok(conn_source, conn_target).run()
                    MigrasiMember(conn_source, conn_target).run()
                    MigrasiPembelian(conn_source, conn_target).run()
                    MigrasiPenjualan(conn_source, conn_target).run()
                    MigrasiDetailPenjualan(conn_source, conn_target).run()
                    MigrasiPenjualanKredit(conn_source, conn_target).run()
                    
                    logger.info("\n✓✓✓ SEMUA MIGRASI SELESAI ✓✓✓")
                else:
                    logger.info("Migrasi dibatalkan")
            
            elif pilihan == '0':
                logger.info("Keluar dari program...")
                break
            
            else:
                print("⚠ Pilihan tidak valid!")
        
        except KeyboardInterrupt:
            logger.info("\n\n⛔ Program dibatalkan oleh user")
            break
        
        except Exception as e:
            logger.error(f"✗ Terjadi error: {e}")
            import traceback
            traceback.print_exc()
    
    # Tutup koneksi
    if conn_source and conn_source.is_connected():
        conn_source.close()
    if conn_target and conn_target.is_connected():
        conn_target.close()
    
    logger.info("\n✓ Program selesai")


if __name__ == "__main__":
    main()