from flask import Flask, render_template, request, jsonify, redirect, url_for, session
import mysql.connector
from datetime import datetime, timedelta
import calendar
import traceback
import os
from functools import wraps
import random
import string
from flask_cors import CORS  

app = Flask(__name__)
app.secret_key = "rahasia_kasir_koperasi"

# ===============================
# ===== INISIALISASI CORS =======
# ===============================
CORS(app, resources={r"/*": {"origins": "*"}}, supports_credentials=True)


@app.after_request
def add_cors_headers(response):
    """Tambahkan header CORS untuk semua response"""
    response.headers['Access-Control-Allow-Origin'] = '*'
    response.headers['Access-Control-Allow-Headers'] = 'Content-Type, Authorization, X-Requested-With'
    response.headers['Access-Control-Allow-Methods'] = 'GET, POST, PUT, DELETE, OPTIONS'
    response.headers['Access-Control-Allow-Credentials'] = 'true'
    return response

@app.before_request
def handle_preflight():
    """Handle OPTIONS method untuk CORS preflight"""
    if request.method == "OPTIONS":
        response = jsonify({"status": "success"})
        response.headers.add("Access-Control-Allow-Origin", "*")
        response.headers.add("Access-Control-Allow-Headers", "*")
        response.headers.add("Access-Control-Allow-Methods", "*")
        return response
        
# Redundant app initialization removed

# ===============================
# ===== Decorator untuk Login ===
# ===============================
def login_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'user_id' not in session:
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return decorated_function

# ===============================
# ===== Decorator Role Required =
# ===============================
def role_required(*roles):
    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            jabatan = session.get('jabatan')
            # Admin bisa akses semua
            if jabatan == 'admin' or jabatan in roles:
                return f(*args, **kwargs)
            return "Akses ditolak: Anda tidak memiliki izin untuk mengakses halaman ini.", 403
        return decorated_function
    return decorator


# ===============================
# ===== Koneksi ke Database =====
# ===============================
# Di function get_db(), ubah host:
def get_db():
    return mysql.connector.connect(
        host="127.0.0.1",  # atau IP server database Anda
        port=8889,
        user="root",
        password="root",
        database="kasir_koperasi",
        charset="utf8mb4",
        use_unicode=True
    )

def get_db_faktur():
    """Fallback connection for faktur database"""
    return get_db()

# ===============================
# === Helper: Generate Kode Barang Unik
# ===============================
def generate_kode_barang():
    """Generate kode barang unik dengan format BRG-XXXXXX"""
    conn = get_db()
    cur = conn.cursor()
    
    while True:
        # Generate random 6 digit alphanumeric
        random_code = ''.join(random.choices(string.ascii_uppercase + string.digits, k=6))
        kode = f"BRG-{random_code}"
        
        # Check if code already exists
        cur.execute("SELECT COUNT(*) FROM barang WHERE kode_barang = %s", (kode,))
        if cur.fetchone()[0] == 0:
            cur.close()
            conn.close()
            return kode
    
# ===============================
# === Helper: sinkron harga_jual
# ===============================
def sinkron_harga_jual(conn, id_barang):
    cur = conn.cursor(dictionary=True)
    try:
        cur.execute("SELECT MAX(harga_jual) AS max_harga FROM detail_barang WHERE id_barang = %s", (id_barang,))
        row = cur.fetchone()
        if row and row["max_harga"] is not None:
            max_harga = row["max_harga"]
            cur.execute("UPDATE detail_barang SET harga_jual = %s WHERE id_barang = %s", (max_harga, id_barang))
            conn.commit()
    finally:
        cur.close()

# ===============================
# ===== Custom Filter: Format Rupiah =====
# ===============================
def format_rupiah(value):
    """Format nilai ke format Rupiah Indonesia"""
    try:
        value = int(float(value))
        return f"Rp {value:,}".replace(",", ".")
    except (ValueError, TypeError):
        return "Rp 0"

app.jinja_env.filters['rupiah'] = format_rupiah

# ===============================
# ===== Helper: Generate Nomor Faktur =====
# ===============================
def generate_nomor_faktur(tipe="penjualan"):
    """
    Generate nomor faktur dengan format:
    - Penjualan: JP + YYMMDDHHmmss (contoh: JP001031024)
    - Pembelian: PB + YYMMDDHHmmss (contoh: PB001031024)
    """
    now = datetime.now()
    prefix = "JP" if tipe == "penjualan" else "PB"
    timestamp = now.strftime("%y%m%d%H%M%S")
    return f"{prefix}{timestamp}"

# ===============================
# ===== Helper: Simpan Faktur Penjualan =====
# ===============================
def simpan_faktur_penjualan(id_penjualan, faktur, html_content=None):
    """Simpan atau update faktur penjualan dengan HTML content"""
    try:
        conn = get_db()
        cur = conn.cursor(dictionary=True)
        
        # Cek apakah faktur sudah ada
        cur.execute("""
            SELECT id_faktur_penjualan 
            FROM faktur_penjualan 
            WHERE faktur = %s
        """, (faktur,))
        
        existing = cur.fetchone()
        
        if existing and html_content:
            # Update HTML content jika faktur sudah ada
            cur.execute("""
                UPDATE faktur_penjualan 
                SET html_content = %s, dicetak_pada = NOW()
                WHERE faktur = %s
            """, (html_content, faktur))
            id_faktur = existing['id_faktur_penjualan']
        elif not existing:
            # Faktur belum ada, ambil data dari penjualan
            cur.execute("""
                SELECT p.*, c.nama_customer, c.alamat, c.telepon as telepon_customer,
                       pt.nama_petugas,
                       (SELECT COALESCE(SUM(subtotal), 0) FROM detail_penjualan WHERE id_penjualan = p.id_penjualan) as subtotal,
                       (SELECT COALESCE(SUM(diskon), 0) FROM detail_penjualan WHERE id_penjualan = p.id_penjualan) as total_diskon
                FROM penjualan p
                LEFT JOIN customer c ON p.id_customer = c.id_customer
                LEFT JOIN petugas pt ON p.id_petugas = pt.id_petugas
                WHERE p.id_penjualan = %s
            """, (id_penjualan,))
            
            data_penjualan = cur.fetchone()
            
            if not data_penjualan:
                cur.close()
                conn.close()
                return None
            
            # Tentukan nama customer
            nama_customer = data_penjualan.get('nama_customer') or data_penjualan.get('nama_pembeli') or 'Customer Umum'
            telepon = data_penjualan.get('telepon_customer') or data_penjualan.get('nomor_telepon')
            alamat = data_penjualan.get('alamat')
            
            # Generate terbilang
            terbilang = angka_ke_terbilang(data_penjualan['total_harga']).capitalize() + " Rupiah"
            
            # Insert faktur baru
            cur.execute("""
                INSERT INTO faktur_penjualan (
                    faktur, id_penjualan, id_customer, no_anggota,
                    nama_customer, nomor_telepon, alamat_customer,
                    tanggal_faktur, subtotal, total_diskon, grand_total, terbilang,
                    metode_pembayaran, status_pembayaran, catatan,
                    id_petugas, nama_petugas, html_content, dicetak_pada
                ) VALUES (
                    %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW()
                )
            """, (
                faktur, id_penjualan, data_penjualan.get('id_customer'), data_penjualan.get('no_anggota'),
                nama_customer, telepon, alamat,
                data_penjualan['tanggal'], data_penjualan['subtotal'], data_penjualan['total_diskon'],
                data_penjualan['total_harga'], terbilang,
                data_penjualan.get('metode_pembayaran', 'Tunai'), 'lunas', data_penjualan.get('keterangan'),
                data_penjualan.get('id_petugas'), data_penjualan.get('nama_petugas'), html_content
            ))
            id_faktur = cur.lastrowid
        else:
            id_faktur = existing['id_faktur_penjualan']
        
        conn.commit()
        cur.close()
        conn.close()
        return id_faktur
        
    except Exception as e:
        print(f"Error simpan_faktur_penjualan: {e}")
        traceback.print_exc()
        return None


# ===============================
# ===== Helper: Buat Nomor Faktur =====
# ===============================
def buat_nomor_faktur(tipe="penjualan"):
    """Buat nomor faktur dengan format: JP/Tahun/Bulan/Tanggal/NomorUrut"""
    try:
        conn = get_db()
        cur = conn.cursor(dictionary=True)
        
        now = datetime.now()
        prefix = "JP" if tipe == "penjualan" else "PB"
        year = now.strftime("%y")
        month = now.strftime("%m")
        day = now.strftime("%d")
        
        # Cari nomor urut terakhir hari ini
        if tipe == "penjualan":
            cur.execute("""
                SELECT COUNT(*) as total 
                FROM penjualan 
                WHERE DATE(tanggal) = CURDATE()
            """)
        else:
            cur.execute("""
                SELECT COUNT(*) as total 
                FROM pembelian 
                WHERE DATE(tanggal) = CURDATE()
            """)
        
        total_hari_ini = cur.fetchone()['total']
        nomor_urut = total_hari_ini + 1
        
        # Format: JP230101001 (JP + YYMMDD + 3 digit urut)
        nomor_faktur = f"{prefix}{year}{month}{day}{nomor_urut:03d}"
        
        cur.close()
        conn.close()
        
        return nomor_faktur
        
    except Exception as e:
        print(f"Error buat_nomor_faktur: {e}")
        # Fallback ke timestamp
        timestamp = datetime.now().strftime("%y%m%d%H%M%S")
        return f"{prefix}{timestamp}"

# ===============================
# ===== Helper: Simpan Faktur ke Database Faktur =====
# ===============================
def simpan_faktur(tipe, ref_id, nomor_faktur, tanggal, pelanggan, total, html_content=None):
    """Simpan faktur ke database faktur.faktur_master"""
    try:
        conn = get_db_faktur()
        cur = conn.cursor(dictionary=True)
        
        cur.execute("""
            INSERT INTO faktur_master 
            (tipe, ref_id, nomor_faktur, tanggal, pelanggan, total, html, created_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, NOW())
        """, (tipe, ref_id, nomor_faktur, tanggal, pelanggan, total, html_content))
        
        id_faktur = cur.lastrowid
        conn.commit()
        cur.close()
        conn.close()
        
        return id_faktur
        
    except Exception as e:
        print(f"Error simpan_faktur: {e}")
        traceback.print_exc()
        return None

def simpan_faktur_pembelian(id_pembelian, faktur, html_content=None):
    """Simpan faktur pembelian dengan timestamp yang benar"""
    try:
        conn = get_db()
        cur = conn.cursor(dictionary=True)
        
        # Ambil data pembelian untuk mendapatkan timestamp asli
        cur.execute("""
            SELECT p.*, s.nama_supplier, s.nama_kontak, s.telepon, s.alamat
            FROM pembelian p
            LEFT JOIN supplier s ON p.id_supplier = s.id_supplier
            WHERE p.id_pembelian = %s
        """, (id_pembelian,))
        
        data_pembelian = cur.fetchone()
        
        if not data_pembelian:
            return None
        
        # Gunakan tanggal dari transaksi pembelian
        tanggal_faktur = data_pembelian['tanggal'] or datetime.now()
        
        # Hitung total
        cur.execute("""
            SELECT SUM(jumlah * harga_beli) as total
            FROM detail_pembelian
            WHERE id_pembelian = %s
        """, (id_pembelian,))
        
        total_result = cur.fetchone()
        total = total_result['total'] if total_result else 0
        
        # Cek apakah faktur sudah ada
        cur.execute("""
            SELECT id_faktur_pembelian 
            FROM faktur_pembelian 
            WHERE faktur = %s
        """, (faktur,))
        
        existing = cur.fetchone()
        
        if existing:
            # Update jika sudah ada
            cur.execute("""
                UPDATE faktur_pembelian 
                SET html_content = %s, 
                    dicetak_pada = %s
                WHERE faktur = %s
            """, (html_content, tanggal_faktur, faktur))
            id_faktur = existing['id_faktur_pembelian']
        else:
            # Insert baru
            cur.execute("""
                INSERT INTO faktur_pembelian (
                    faktur, id_pembelian, id_supplier,
                    nama_supplier, nama_kontak, telepon_supplier, alamat_supplier,
                    tanggal_faktur, subtotal, grand_total,
                    metode_pembayaran, status_pembayaran,
                    id_petugas, nama_petugas, html_content,
                    dibuat_pada, dicetak_pada
                ) VALUES (
                    %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
                )
            """, (
                faktur, id_pembelian, data_pembelian.get('id_supplier'),
                data_pembelian.get('nama_supplier', 'Supplier Umum'),
                data_pembelian.get('nama_kontak', '-'),
                data_pembelian.get('telepon', '-'),
                data_pembelian.get('alamat', '-'),
                tanggal_faktur,  # PERBAIKAN: gunakan tanggal transaksi
                total, total,
                data_pembelian.get('metode_pembayaran', 'Tunai'),
                'lunas',
                session.get('user_id'),
                session.get('nama_petugas'),
                html_content,
                tanggal_faktur,  # PERBAIKAN: dibuat_pada sama dengan tanggal transaksi
                tanggal_faktur   # PERBAIKAN: dicetak_pada sama dengan tanggal transaksi
            ))
            id_faktur = cur.lastrowid
        
        conn.commit()
        cur.close()
        conn.close()
        
        return id_faktur
        
    except Exception as e:
        print(f"Error simpan_faktur_pembelian: {e}")
        traceback.print_exc()
        return None


# ===============================
# ===== API ROUTE FAKTUR =====
# ===============================

@app.route("/faktur/penjualan/<faktur>")
@login_required
def lihat_faktur_penjualan(faktur):
    """Lihat faktur penjualan berdasarkan nomor faktur"""
    try:
        conn = get_db()
        cur = conn.cursor(dictionary=True)
        
        # Ambil data faktur
        cur.execute("""
            SELECT * FROM faktur_penjualan WHERE faktur = %s
        """, (faktur,))
        
        data_faktur = cur.fetchone()
        
        if not data_faktur:
            cur.close()
            conn.close()
            return "Faktur tidak ditemukan", 404
        
        # Jika HTML sudah ada, langsung tampilkan
        if data_faktur.get('html_content'):
            cur.close()
            conn.close()
            return data_faktur['html_content']
        
        # Jika belum ada HTML, generate
        cur.execute("""
            SELECT 
                dp.kode_barang,
                b.nama_barang,
                dp.jumlah,
                dp.harga_jual as harga,
                dp.diskon,
                dp.subtotal,
                dp.total
            FROM detail_penjualan dp
            LEFT JOIN barang b ON dp.kode_barang = b.kode_barang
            WHERE dp.faktur = %s
            ORDER BY b.nama_barang
        """, (faktur,))
        
        items = cur.fetchall()
        
        # Format items
        faktur_items = []
        for item in items:
            promo_persen = 0
            if item['subtotal'] > 0:
                promo_persen = round((item['diskon'] / item['subtotal']) * 100, 2)
            
            faktur_items.append({
                "kode": item['kode_barang'] or '-',
                "nama": item['nama_barang'] or 'Barang',
                "jumlah": int(item['jumlah']),
                "unit": "pcs",
                "harga": int(item['harga']),
                "disc": f"{promo_persen}%" if promo_persen > 0 else "0%",
                "subtotal": int(item['total']),
                "pajak": "0%"
            })
        
        cur.close()
        conn.close()
        
        # Render template
        tanggal_str = data_faktur['tanggal_faktur'].strftime("%d/%m/%Y %H:%M:%S")
        
        html_content = render_template("faktur.html",
                                      tipe="penjualan",
                                      nomor_faktur=faktur,
                                      tanggal=tanggal_str,
                                      kepada=data_faktur['nama_customer'],
                                      up=data_faktur['nomor_telepon'] or '-',
                                      alamat=data_faktur['alamat_customer'] or '-',
                                      pengiriman=data_faktur['metode_pembayaran'],
                                      nomor_po="-",
                                      mata_uang="IDR",
                                      term="Cash",
                                      dikirim_ke="-",
                                      items=faktur_items,
                                      terbilang=data_faktur.get('terbilang', ''),
                                      penerima="-",
                                      nama_petugas=data_faktur['nama_petugas'],
                                      total=int(data_faktur['grand_total']),
                                      total_pajak=0,
                                      biaya_kirim=0,
                                      dibayar=int(data_faktur['grand_total']),
                                      saldo=0)
        
        # Simpan HTML
        simpan_faktur_penjualan(data_faktur['id_penjualan'], faktur, html_content)
        
        return html_content
        
    except Exception as e:
        traceback.print_exc()
        return f"Error: {str(e)}", 500

@app.route("/faktur/pembelian/<faktur>")
@login_required
def lihat_faktur_pembelian(faktur):
    """Lihat faktur pembelian berdasarkan nomor faktur"""
    try:
        conn = get_db()
        cur = conn.cursor(dictionary=True)
        
        # Ambil data faktur
        cur.execute("""
            SELECT * FROM faktur_pembelian WHERE faktur = %s
        """, (faktur,))
        
        data_faktur = cur.fetchone()
        
        if not data_faktur:
            cur.close()
            conn.close()
            return "Faktur tidak ditemukan", 404
        
        # Jika HTML sudah ada, langsung tampilkan
        if data_faktur.get('html_content'):
            cur.close()
            conn.close()
            return data_faktur['html_content']
        
        # Generate HTML (logic serupa dengan penjualan)
        # ... (implementasi serupa)
        
        return "Faktur pembelian"
        
    except Exception as e:
        traceback.print_exc()
        return f"Error: {str(e)}", 500

@app.route("/api/faktur/list")
@login_required
def api_list_faktur():
    """Get list semua faktur (penjualan dan pembelian)"""
    try:
        tipe = request.args.get('tipe')  # 'penjualan' atau 'pembelian'
        tanggal_mulai = request.args.get('tanggal_mulai')
        tanggal_selesai = request.args.get('tanggal_selesai')
        
        conn = get_db()
        cur = conn.cursor(dictionary=True)
        
        query = "SELECT * FROM view_all_faktur WHERE 1=1"
        params = []
        
        if tipe:
            query += " AND tipe_faktur = %s"
            params.append(tipe)
        
        if tanggal_mulai:
            query += " AND DATE(tanggal_faktur) >= %s"
            params.append(tanggal_mulai)
        
        if tanggal_selesai:
            query += " AND DATE(tanggal_faktur) <= %s"
            params.append(tanggal_selesai)
        
        query += " ORDER BY tanggal_faktur DESC LIMIT 100"
        
        cur.execute(query, params)
        fakturs = cur.fetchall()
        
        # Format data
        for f in fakturs:
            if f.get('tanggal_faktur'):
                f['tanggal_faktur'] = f['tanggal_faktur'].strftime('%Y-%m-%d %H:%M:%S')
            if f.get('dibuat_pada'):
                f['dibuat_pada'] = f['dibuat_pada'].strftime('%Y-%m-%d %H:%M:%S')
            f['total'] = int(f['total'] or 0)
            f['subtotal'] = int(f['subtotal'] or 0)
            f['total_diskon'] = int(f['total_diskon'] or 0)
        
        cur.close()
        conn.close()
        
        return jsonify({
            "error": False,
            "fakturs": fakturs,
            "total": len(fakturs)
        })
        
    except Exception as e:
        traceback.print_exc()
        return jsonify({"error": True, "message": str(e)}), 500

# ===============================
# === Helper: konversi angka ke terbilang
# ===============================
def angka_ke_terbilang(angka):
    """Konversi angka ke terbilang dalam Bahasa Indonesia"""
    angka = int(angka)
    
    if angka == 0:
        return "nol"
    
    satuan = ["", "satu", "dua", "tiga", "empat", "lima", "enam", "tujuh", "delapan", "sembilan"]
    belasan = ["sepuluh", "sebelas", "dua belas", "tiga belas", "empat belas", "lima belas", 
               "enam belas", "tujuh belas", "delapan belas", "sembilan belas"]
    
    def konversi_ratusan(n):
        if n == 0:
            return ""
        elif n < 10:
            return satuan[n]
        elif n < 20:
            return belasan[n - 10]
        elif n < 100:
            return satuan[n // 10] + " puluh" + (" " + satuan[n % 10] if n % 10 != 0 else "")
        else:
            ratus = " seratus" if n // 100 == 1 else " " + satuan[n // 100] + " ratus"
            return ratus.strip() + (" " + konversi_ratusan(n % 100) if n % 100 != 0 else "")
    
    if angka < 1000:
        return konversi_ratusan(angka)
    elif angka < 1000000:
        ribu = "seribu" if angka // 1000 == 1 else konversi_ratusan(angka // 1000) + " ribu"
        return ribu + (" " + konversi_ratusan(angka % 1000) if angka % 1000 != 0 else "")
    elif angka < 1000000000:
        juta = konversi_ratusan(angka // 1000000) + " juta"
        return juta + (" " + angka_ke_terbilang(angka % 1000000) if angka % 1000000 != 0 else "")
    else:
        miliar = konversi_ratusan(angka // 1000000000) + " miliar"
        return miliar + (" " + angka_ke_terbilang(angka % 1000000000) if angka % 1000000000 != 0 else "")

# ===============================
# ===== Login & Logout ==========
# ===============================
@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = request.form.get("username")
        password = request.form.get("password")
        
        try:
            conn = get_db()
            cur = conn.cursor(dictionary=True)
            cur.execute("""
                SELECT id_petugas, nama_petugas, username, password, jabatan
                FROM petugas 
                WHERE username = %s AND password = %s
            """, (username, password))
            
            user = cur.fetchone()
            cur.close()
            conn.close()
            
            if user:
                session['user_id'] = user['id_petugas']
                session['username'] = user['username']
                session['nama_petugas'] = user['nama_petugas']
                session['jabatan'] = user.get('jabatan', 'kasir')
                # Redirect sesuai jabatan
                if user.get('jabatan') == 'kasir':
                    return redirect(url_for('penjualan'))
                elif user.get('jabatan') == 'gudang':
                    return redirect(url_for('pembelian'))
                else:
                    return redirect(url_for('index'))
            else:
                return render_template("login.html", error="Username atau password salah!")
                
        except Exception as e:
            print(f"Error login: {e}")
            return render_template("login.html", error="Terjadi kesalahan sistem!")
    
    # Jika sudah login, redirect sesuai jabatan
    if 'user_id' in session:
        jabatan = session.get('jabatan')
        if jabatan == 'kasir':
            return redirect(url_for('penjualan'))
        elif jabatan == 'gudang':
            return redirect(url_for('pembelian'))
        else:
            return redirect(url_for('index'))
    
    return render_template("login.html")

@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for('login'))

# ===============================
# ===== Halaman Utama ===========
# ===============================
@app.route("/")
@login_required
def index():
    return render_template("index.html", datetime=datetime, nama_petugas=session.get('nama_petugas'))

# ===============================
# ===== API TAMBAH BARANG BARU ==
# ===============================
@app.route("/tambah_barang", methods=["GET", "POST"])
@login_required
def tambah_barang():
    if request.method == "POST":
        try:
            data = request.get_json(force=True)
            
            #  DEFENSIVE HANDLING untuk field yang bisa None
            nama_barang = (data.get("nama_barang") or "").strip()
            kode_barang_manual = (data.get("kode_barang") or "").strip()
            barcode = (data.get("barcode") or "").strip()
            keterangan = (data.get("keterangan") or "").strip()
            
            #  ID bisa None atau integer
            id_supplier = data.get("id_supplier")
            id_kategori = data.get("id_kategori")
            
            # Convert empty string ke None
            if id_supplier == "":
                id_supplier = None
            if id_kategori == "":
                id_kategori = None
            
            if not nama_barang:
                return jsonify({"error": True, "message": "Nama barang wajib diisi!"}), 400
            
            #  VALIDASI BARCODE FLEKSIBEL
            if barcode:
                import re
                if not re.match(r'^[a-zA-Z0-9\-_]+$', barcode):
                    return jsonify({
                        "error": True, 
                        "message": "Barcode hanya boleh berisi huruf, angka, tanda hubung (-), dan underscore (_)"
                    }, 400)
            
            conn = get_db()
            cur = conn.cursor(dictionary=True)
            
            # Generate kode barang jika tidak diisi
            if kode_barang_manual:
                # Cek apakah kode sudah digunakan
                cur.execute("SELECT COUNT(*) as total FROM barang WHERE kode_barang = %s", (kode_barang_manual,))
                if cur.fetchone()['total'] > 0:
                    cur.close()
                    conn.close()
                    return jsonify({
                        "error": True, 
                        "message": f"Kode barang '{kode_barang_manual}' sudah digunakan!"
                    }), 400
                kode_barang = kode_barang_manual
            else:
                kode_barang = generate_kode_barang()
            
            #  CEK APAKAH BARCODE SUDAH DIGUNAKAN
            if barcode:
                cur.execute("""
                    SELECT kode_barang, nama_barang 
                    FROM barang 
                    WHERE barcode = %s
                """, (barcode,))
                existing = cur.fetchone()
                
                if existing:
                    cur.close()
                    conn.close()
                    return jsonify({
                        "error": True, 
                        "message": f"Barcode '{barcode}' sudah digunakan oleh: {existing['nama_barang']} ({existing['kode_barang']})"
                    }), 400
            
            #  INSERT BARANG dengan handling None
            cur.execute("""
                INSERT INTO barang (kode_barang, nama_barang, barcode, id_supplier, id_kategori, keterangan, dibuat_pada)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
            """, (
                kode_barang, 
                nama_barang, 
                barcode if barcode else None,
                id_supplier,
                id_kategori,
                keterangan if keterangan else None,
                datetime.now()
            ))
            
            id_barang = cur.lastrowid
            
            # Insert detail_barang dengan harga 0
            cur.execute("""
                INSERT INTO detail_barang (id_barang, harga_beli, margin, harga_jual, stok, dibuat_pada)
                VALUES (%s, 0, 0, 0, 0, %s)
            """, (id_barang, datetime.now()))
            
            conn.commit()
            cur.close()
            conn.close()
            
            return jsonify({
                "error": False,
                "message": "✅ Barang berhasil ditambahkan!",
                "kode_barang": kode_barang,
                "nama_barang": nama_barang,
                "barcode": barcode if barcode else None,
                "id_barang": id_barang
            })
            
        except Exception as e:
            tb = traceback.format_exc()
            print("❌ ERROR TAMBAH BARANG:")
            print(tb)
            return jsonify({
                "error": True, 
                "message": f"Terjadi kesalahan: {str(e)}",
                "trace": tb
            }), 500
    
    return render_template("tambah_barang.html", nama_petugas=session.get('nama_petugas'))

# ===============================
# ===== HALAMAN BARCODE SCANNER =
# ===============================
@app.route("/barcode-scanner")
@login_required
def barcode_scanner():
    return render_template("barcode_scanner.html", nama_petugas=session.get('nama_petugas'))

# ===============================
# ===== API UPDATE BARCODE ======
# ===============================
@app.route("/api/update_barcode", methods=["POST"])
@login_required
def update_barcode():
    """Update barcode untuk barang yang sudah ada"""
    try:
        data = request.get_json(force=True)
        kode_barang = data.get("kode_barang", "").strip()
        barcode = data.get("barcode", "").strip()
        
        if not kode_barang or not barcode:
            return jsonify({"error": True, "message": "Kode barang dan barcode wajib diisi!"}), 400
        
        conn = get_db()
        cur = conn.cursor(dictionary=True)
        
        # Cek apakah kode barang ada
        cur.execute("SELECT id_barang, nama_barang FROM barang WHERE kode_barang = %s", (kode_barang,))
        barang = cur.fetchone()
        
        if not barang:
            cur.close()
            conn.close()
            return jsonify({"error": True, "message": "Kode barang tidak ditemukan!"}), 404
        
        # Cek apakah barcode sudah digunakan barang lain
        cur.execute("SELECT kode_barang, nama_barang FROM barang WHERE barcode = %s AND kode_barang != %s", (barcode, kode_barang))
        existing = cur.fetchone()
        
        if existing:
            cur.close()
            conn.close()
            return jsonify({
                "error": True, 
                "message": f"Barcode sudah digunakan oleh barang: {existing['nama_barang']} ({existing['kode_barang']})"
            }), 400
        
        # Update barcode
        cur.execute("UPDATE barang SET barcode = %s WHERE kode_barang = %s", (barcode, kode_barang))
        conn.commit()
        
        cur.close()
        conn.close()
        
        return jsonify({
            "error": False,
            "message": "Barcode berhasil disimpan!",
            "kode_barang": kode_barang,
            "nama_barang": barang['nama_barang'],
            "barcode": barcode
        })
        
    except Exception as e:
        tb = traceback.format_exc()
        print(tb)
        return jsonify({"error": True, "message": str(e), "trace": tb}), 500

# ===============================
# ===== API GET BARANG BY BARCODE
# ===============================
@app.route("/api/get_barang_by_barcode/<barcode>")
@login_required
def get_barang_by_barcode(barcode):
    """Ambil data barang berdasarkan barcode"""
    try:
        conn = get_db()
        cur = conn.cursor(dictionary=True)
        
        # Cari barang berdasarkan barcode
        cur.execute("""
            SELECT b.id_barang, b.nama_barang, b.kode_barang, b.barcode, d.id_detail,
                   d.harga_beli, d.margin, d.harga_jual, d.stok
            FROM barang b
            JOIN detail_barang d ON b.id_barang = d.id_barang
            WHERE b.barcode = %s
            ORDER BY d.harga_jual DESC, d.dibuat_pada DESC
            LIMIT 1
        """, (barcode,))
        
        barang = cur.fetchone()
        cur.close()
        conn.close()

        if not barang:
            return jsonify({"error": True, "message": "Barcode tidak ditemukan"}), 404

        return jsonify({
            "error": False,
            "id_detail": barang["id_detail"],
            "kode_barang": barang["kode_barang"],
            "nama_barang": barang["nama_barang"],
            "barcode": barang["barcode"],
            "harga_beli": int(round(float(barang["harga_beli"]))),
            "margin": round(float(barang["margin"] or 0), 2),
            "harga_jual": int(round(float(barang["harga_jual"]))),
            "stok": int(barang["stok"] or 0)
        })

    except Exception as e:
        tb = traceback.format_exc()
        print(tb)
        return jsonify({"error": True, "message": str(e), "trace": tb}), 500
    
# ===============================
# ===== API RESET DATABASE ======
# ===============================
@app.route("/api/reset_database", methods=["POST"])
@login_required
def reset_database():
    """Reset semua data transaksi (penjualan, pembelian, faktur) dan stok barang ke 0"""
    try:
        conn = get_db()
        cur = conn.cursor()
        
        # Hapus semua detail penjualan
        cur.execute("DELETE FROM detail_penjualan")
        
        # Hapus semua penjualan
        cur.execute("DELETE FROM penjualan")
        
        # Hapus semua detail pembelian
        cur.execute("DELETE FROM detail_pembelian")
        
        # Hapus semua pembelian
        cur.execute("DELETE FROM pembelian")
        
        # Reset stok semua barang ke 0
        cur.execute("UPDATE detail_barang SET stok = 0")
        
        # Reset AUTO_INCREMENT
        cur.execute("ALTER TABLE penjualan AUTO_INCREMENT = 1")
        cur.execute("ALTER TABLE detail_penjualan AUTO_INCREMENT = 1")
        cur.execute("ALTER TABLE pembelian AUTO_INCREMENT = 1")
        cur.execute("ALTER TABLE detail_pembelian AUTO_INCREMENT = 1")
        
        conn.commit()
        cur.close()
        conn.close()
        
        # Hapus semua faktur dari database faktur
        conn_faktur = get_db_faktur()
        cur_faktur = conn_faktur.cursor()
        
        cur_faktur.execute("DELETE FROM faktur_master")
        cur_faktur.execute("ALTER TABLE faktur_master AUTO_INCREMENT = 1")
        
        conn_faktur.commit()
        cur_faktur.close()
        conn_faktur.close()
        
        return jsonify({
            "error": False,
            "message": "Database berhasil direset! Semua transaksi dan stok telah dihapus."
        })
        
    except Exception as e:
        tb = traceback.format_exc()
        print(tb)
        return jsonify({
            "error": True,
            "message": f"Gagal reset database: {str(e)}",
            "trace": tb
        }), 500

# ===== API Dashboard Stats =====
# ===== API Dashboard Stats =====
# ===== API Dashboard Stats =====
@app.route("/api/dashboard_stats")
@login_required
def dashboard_stats():
    """API endpoint untuk mendapatkan statistik dashboard secara dinamis"""
    try:
        conn = get_db()
        cur = conn.cursor(dictionary=True)

        # ===== 1. STATISTIK PENJUALAN (dari detail_penjualan - SUM ITEM LEVEL) =====
        now = datetime.now()
        today = now.date()
        current_month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        current_year_start = now.replace(month=1, day=1, hour=0, minute=0, second=0, microsecond=0)
        
        # Penjualan Hari Ini (dari detail_penjualan - SUM dari item yang terjual)
        cur.execute("""
            SELECT COALESCE(SUM(dp.total), 0) as total
            FROM detail_penjualan dp
            JOIN penjualan p ON dp.id_penjualan = p.id_penjualan
            WHERE DATE(p.tanggal) = %s
        """, (today,))
        penjualan_hari = cur.fetchone()['total']

        # Penjualan Bulan Ini (dari detail_penjualan)
        cur.execute("""
            SELECT COALESCE(SUM(dp.total), 0) as total
            FROM detail_penjualan dp
            JOIN penjualan p ON dp.id_penjualan = p.id_penjualan
            WHERE p.tanggal >= %s
        """, (current_month_start,))
        penjualan_bulan = cur.fetchone()['total']

        # Penjualan Tahun Ini (dari detail_penjualan)
        cur.execute("""
            SELECT COALESCE(SUM(dp.total), 0) as total
            FROM detail_penjualan dp
            JOIN penjualan p ON dp.id_penjualan = p.id_penjualan
            WHERE p.tanggal >= %s
        """, (current_year_start,))
        penjualan_tahun = cur.fetchone()['total']

        # Total Semua Penjualan (dari detail_penjualan)
        cur.execute("""
            SELECT COALESCE(SUM(dp.total), 0) as total
            FROM detail_penjualan dp
        """)
        penjualan_total = cur.fetchone()['total']
        
        # ===== 2. STATISTIK LABA (dari detail_penjualan - KONSISTEN) =====
        # Laba Hari Ini
        cur.execute("""
            SELECT 
                COALESCE(SUM(dp.total), 0) as pendapatan_aktual,
                COALESCE(SUM(dp.harga_beli * dp.jumlah), 0) as hpp
            FROM detail_penjualan dp
            JOIN penjualan p ON dp.id_penjualan = p.id_penjualan
            WHERE DATE(p.tanggal) = %s
        """, (today,))
        result = cur.fetchone()
        laba_hari_data = result if result else {'pendapatan_aktual': 0, 'hpp': 0}
        laba_hari = (laba_hari_data['pendapatan_aktual'] or 0) - (laba_hari_data['hpp'] or 0)
        
        # Laba Bulan Ini
        cur.execute("""
            SELECT 
                COALESCE(SUM(dp.total), 0) as pendapatan_aktual,
                COALESCE(SUM(dp.harga_beli * dp.jumlah), 0) as hpp
            FROM detail_penjualan dp
            JOIN penjualan p ON dp.id_penjualan = p.id_penjualan
            WHERE p.tanggal >= %s
        """, (current_month_start,))
        result = cur.fetchone()
        laba_bulan_data = result if result else {'pendapatan_aktual': 0, 'hpp': 0}
        laba_bulan = (laba_bulan_data['pendapatan_aktual'] or 0) - (laba_bulan_data['hpp'] or 0)
        
        # Laba Tahun Ini
        cur.execute("""
            SELECT 
                COALESCE(SUM(dp.total), 0) as pendapatan_aktual,
                COALESCE(SUM(dp.harga_beli * dp.jumlah), 0) as hpp
            FROM detail_penjualan dp
            JOIN penjualan p ON dp.id_penjualan = p.id_penjualan
            WHERE p.tanggal >= %s
        """, (current_year_start,))
        result = cur.fetchone()
        laba_tahun_data = result if result else {'pendapatan_aktual': 0, 'hpp': 0}
        laba_tahun = (laba_tahun_data['pendapatan_aktual'] or 0) - (laba_tahun_data['hpp'] or 0)
        
        # Total Laba (SEMUA PERIODE)
        cur.execute("""
            SELECT 
                COALESCE(SUM(dp.total), 0) as pendapatan_aktual,
                COALESCE(SUM(dp.harga_beli * dp.jumlah), 0) as hpp
            FROM detail_penjualan dp
        """)
        laba_total_data = cur.fetchone()
        laba_total = (laba_total_data['pendapatan_aktual'] or 0) - (laba_total_data['hpp'] or 0)
        
        # Laba Tahun Ini
        cur.execute("""
            SELECT 
                COALESCE(SUM(dp.total), 0) as pendapatan_aktual,
                COALESCE(SUM(dp.harga_beli * dp.jumlah), 0) as hpp,
                COALESCE(SUM(dp.total - (dp.harga_beli * dp.jumlah)), 0) as laba_bersih
            FROM detail_penjualan dp
            JOIN penjualan p ON dp.id_penjualan = p.id_penjualan
            WHERE p.tanggal >= %s
        """, (current_year_start,))
        laba_tahun_data = cur.fetchone()
        laba_tahun = laba_tahun_data['laba_bersih'] or 0
        
        # Total Laba
        cur.execute("""
            SELECT 
                COALESCE(SUM(dp.total), 0) as pendapatan_aktual,
                COALESCE(SUM(dp.harga_beli * dp.jumlah), 0) as hpp,
                COALESCE(SUM(dp.total - (dp.harga_beli * dp.jumlah)), 0) as laba_bersih
            FROM detail_penjualan dp
        """)
        laba_total_data = cur.fetchone()
        laba_total = laba_total_data['laba_bersih'] or 0
        
        # ===== 3. INFO CARDS =====
        # Jumlah Produk (unique barang)
        cur.execute("SELECT COUNT(*) as jumlah FROM barang")
        jumlah_produk = cur.fetchone()['jumlah']
        
        # Jumlah Invoice (dari tabel faktur_penjualan - yang sudah ada di database yang sama)
        cur.execute("SELECT COUNT(*) as jumlah FROM faktur_penjualan")
        jumlah_invoice = cur.fetchone()['jumlah']
        
        # Produk Terjual (total item terjual keseluruhan)
        cur.execute("""
            SELECT COALESCE(SUM(dp.jumlah), 0) as total
            FROM detail_penjualan dp
        """)
        produk_terjual = cur.fetchone()['total']
        
        # Rata-rata Transaksi (bulan ini)
        cur.execute("""
            SELECT COUNT(*) as total_transaksi
            FROM penjualan
            WHERE tanggal >= %s
        """, (current_month_start,))
        total_transaksi = cur.fetchone()['total_transaksi']
        rata_transaksi = int(penjualan_bulan / total_transaksi) if total_transaksi > 0 else 0
        
        # ===== 4. ANALISIS LABA RUGI (BULAN INI) - MENGIKUTI LAPORAN LABA RUGI =====
        # Pendapatan Penjualan (menggunakan pendapatan aktual dari detail_penjualan)
        pendapatan = laba_bulan_data['pendapatan_aktual'] or 0
        
        # Harga Pokok Penjualan (HPP)
        hpp = laba_bulan_data['hpp'] or 0
        
        # Laba Kotor = Pendapatan - HPP
        laba_kotor = pendapatan - hpp
        
        # Laba Bersih (sudah dikurangi diskon di detail_penjualan)
        laba_bersih = laba_kotor
        
        # ===== 5. GRAFIK PENJUALAN HARIAN (30 hari terakhir - dari detail_penjualan) =====
        cur.execute("""
            SELECT 
                DATE(p.tanggal) as tanggal,
                COALESCE(SUM(dp.total), 0) as total
            FROM detail_penjualan dp
            JOIN penjualan p ON dp.id_penjualan = p.id_penjualan
            WHERE p.tanggal >= DATE_SUB(CURDATE(), INTERVAL 30 DAY)
            GROUP BY DATE(p.tanggal)
            ORDER BY DATE(p.tanggal) ASC
        """)
        data_harian = cur.fetchall()
        
        # Generate 30 hari terakhir dengan data 0 jika tidak ada transaksi
        grafik_harian_labels = []
        grafik_harian_data = []
        data_harian_dict = {str(row['tanggal']): float(row['total']) for row in data_harian}
        
        for i in range(29, -1, -1):
            date = today - timedelta(days=i)
            date_str = str(date)
            grafik_harian_labels.append(date.strftime('%d/%m'))
            grafik_harian_data.append(data_harian_dict.get(date_str, 0))
        
        # ===== 6. GRAFIK PENJUALAN BULANAN (12 bulan terakhir - dari detail_penjualan) =====
        cur.execute("""
            SELECT 
                DATE_FORMAT(p.tanggal, '%%Y-%%m') as bulan_key,
                MONTH(p.tanggal) as bulan_num,
                YEAR(p.tanggal) as tahun_num,
                COALESCE(SUM(dp.total), 0) as total
            FROM detail_penjualan dp
            JOIN penjualan p ON dp.id_penjualan = p.id_penjualan
            WHERE p.tanggal >= DATE_SUB(CURDATE(), INTERVAL 12 MONTH)
            GROUP BY DATE_FORMAT(p.tanggal, '%%Y-%%m'), bulan_num, tahun_num
            ORDER BY tahun_num ASC, bulan_num ASC
        """)
        data_bulanan = cur.fetchall()


        grafik_bulanan_labels = []
        grafik_bulanan_data = []

        # Nama bulan dalam Bahasa Indonesia
        nama_bulan = ['Jan', 'Feb', 'Mar', 'Apr', 'Mei', 'Jun', 'Jul', 'Agu', 'Sep', 'Okt', 'Nov', 'Des']

        # Buat dictionary untuk mapping data
        data_dict = {}
        for row in data_bulanan:
            key = f"{row['tahun_num']:04d}-{row['bulan_num']:02d}"
            data_dict[key] = float(row['total'])

        # Generate 12 bulan terakhir dari bulan saat ini mundur ke belakang
        current_date = now
        for i in range(11, -1, -1):
            # Hitung bulan target
            target_date = current_date - timedelta(days=30*i)
            tahun = target_date.year
            bulan = target_date.month
            
            # Format key
            month_key = f"{tahun:04d}-{bulan:02d}"
            
            # Format label untuk chart (Jan 25)
            month_label = f"{nama_bulan[bulan-1]} {str(tahun)[-2:]}"
            
            # Ambil data atau 0 jika tidak ada
            total_bulan = data_dict.get(month_key, 0)
            
            grafik_bulanan_labels.append(month_label)
            grafik_bulanan_data.append(total_bulan)

        # Pastikan kita punya 12 data point
        if len(grafik_bulanan_labels) < 12:
            pass
        elif len(grafik_bulanan_labels) > 12:
            grafik_bulanan_labels = grafik_bulanan_labels[-12:]
            grafik_bulanan_data = grafik_bulanan_data[-12:]

        cur.close()
        conn.close()
        
        # ===== 7. RESPONSE JSON =====
        return jsonify({
            "error": False,
            "penjualan": {
                "hari_ini": int(penjualan_hari),
                "bulan_ini": int(penjualan_bulan),
                "tahun_ini": int(penjualan_tahun),
                "total": int(penjualan_total)
            },
            "laba": {
                "hari_ini": int(laba_hari),
                "bulan_ini": int(laba_bulan),
                "tahun_ini": int(laba_tahun),
                "total": int(laba_total)
            },
            "info": {
                "jumlah_produk": jumlah_produk,
                "jumlah_invoice": jumlah_invoice,
                "produk_terjual": int(produk_terjual),
                "rata_transaksi": rata_transaksi,
                "total_transaksi_bulan": int(total_transaksi)  # Tambahkan ini untuk halaman laporan
            },
            "profit_loss": {
                "pendapatan": int(pendapatan),
                "hpp": int(hpp),
                "laba_kotor": int(laba_kotor),
                "laba_bersih": int(laba_bersih),
                "margin": round((laba_bersih / pendapatan * 100) if pendapatan > 0 else 0, 2)
            },
            "grafik_harian": {
                "labels": grafik_harian_labels,
                "data": grafik_harian_data
            },
            "grafik_bulanan": {
                "labels": grafik_bulanan_labels,
                "data": grafik_bulanan_data
            }
        })
        
    except Exception as e:
        tb = traceback.format_exc()
        print(tb)
        return jsonify({
            "error": True, 
            "message": str(e), 
            "trace": tb
        }), 500

# ===============================
# ===== Ambil Barang by KODE atau BARCODE ====
# ===============================
@app.route("/get_barang/<kode>")
@login_required
def get_barang(kode):
    try:
        conn = get_db()
        cur = conn.cursor(dictionary=True)
        
        # 1. Cari detail_barang dengan stok > 0, urutkan harga_jual DESC, stok DESC, dibuat_pada DESC
        cur.execute("""
            SELECT b.id_barang, b.nama_barang, b.kode_barang, b.barcode, d.id_detail,
                   d.harga_beli, d.margin, d.harga_jual, d.stok
            FROM barang b
            JOIN detail_barang d ON b.id_barang = d.id_barang
            WHERE (b.kode_barang = %s OR b.barcode = %s) AND d.stok > 0
            ORDER BY d.harga_jual DESC, d.stok DESC, d.dibuat_pada DESC
            LIMIT 1
        """, (kode, kode))
        barang = cur.fetchone()

        # 2. Jika tidak ada stok > 0, ambil baris harga_jual tertinggi (stok 0)
        if not barang:
            cur.execute("""
                SELECT b.id_barang, b.nama_barang, b.kode_barang, b.barcode, d.id_detail,
                       d.harga_beli, d.margin, d.harga_jual, d.stok
                FROM barang b
                JOIN detail_barang d ON b.id_barang = d.id_barang
                WHERE b.kode_barang = %s OR b.barcode = %s
                ORDER BY d.harga_jual DESC, d.dibuat_pada DESC
                LIMIT 1
            """, (kode, kode))
            barang = cur.fetchone()

        cur.close()
        conn.close()

        if not barang:
            return jsonify({"error": True, "message": "Kode barang/barcode tidak ditemukan"}), 404

        return jsonify({
            "error": False,
            "id_detail": barang["id_detail"],
            "kode_barang": barang["kode_barang"],
            "nama_barang": barang["nama_barang"],
            "barcode": barang.get("barcode", ""),
            "harga_beli": int(round(float(barang["harga_beli"]))),
            "margin": round(float(barang["margin"] or 0), 2),
            "harga_jual": int(round(float(barang["harga_jual"]))),
            "stok": int(barang["stok"] or 0)
        })

    except Exception as e:
        tb = traceback.format_exc()
        print(tb)
        return jsonify({"error": True, "message": str(e), "trace": tb}), 500

# ===============================
# ===== Pembelian Barang ========
# ===============================
@app.route("/pembelian", methods=["GET", "POST"])
@login_required
@role_required('gudang')
def pembelian():
    if request.method == "POST":
        try:
            data = request.get_json(force=True)
            items = data.get("items", [])
            
            supplier_id = data.get("supplier_id")
            tanggal_pembelian = data.get("tanggal_pembelian")
            metode_pembayaran = data.get("metode_pembayaran", "Tunai")
            keterangan = data.get("keterangan", "").strip()

            if not items:
                return jsonify({"error": True, "message": "Tidak ada barang dibeli"}), 400
            
            conn = get_db()
            cur = conn.cursor(dictionary=True)
            
            #  PERBAIKAN: Handle jika supplier tidak dipilih
            if not supplier_id:
                # Cari supplier dengan nama "Supplier Umum" atau yang pertama
                cur.execute("""
                    SELECT id_supplier FROM supplier 
                    WHERE LOWER(nama_supplier) LIKE '%umum%' 
                    AND status = 'aktif'
                    LIMIT 1
                """)
                supplier_umum = cur.fetchone()
                
                if supplier_umum:
                    supplier_id = supplier_umum["id_supplier"]
                else:
                    # Jika tidak ditemukan, coba cari supplier aktif pertama
                    cur.execute("""
                        SELECT id_supplier FROM supplier 
                        WHERE status = 'aktif'
                        LIMIT 1
                    """)
                    supplier_aktif = cur.fetchone()
                    
                    if supplier_aktif:
                        supplier_id = supplier_aktif["id_supplier"]
                    else:
                        # Buat supplier umum baru jika tabel kosong
                        cur.execute("""
                            INSERT INTO supplier (
                                kode_supplier, nama_supplier, nama_kontak, 
                                telepon, email, alamat, keterangan, status, 
                                dibuat_pada
                            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                        """, (
                            'SUP001',
                            'Supplier Umum',
                            '-',
                            '-',
                            '-',
                            '-',
                            'Supplier default untuk transaksi tanpa pilihan',
                            'aktif',
                            datetime.now()
                        ))
                        supplier_id = cur.lastrowid
                        conn.commit()

            #  GENERATE NOMOR FAKTUR: BP + TAHUN(2 digit) + BULAN + TANGGAL + JAM + MENIT + DETIK
            tanggal_sekarang = datetime.now()
            no_faktur = f"BP{tanggal_sekarang.strftime('%y%m%d%H%M%S')}"
            
            #  Hitung total terlebih dahulu
            total_transaksi = 0
            total_item = 0
            
            for item in items:
                jumlah = int(item.get("jumlah", 0))
                harga_beli = int(item.get("harga_beli", 0))
                total_transaksi += jumlah * harga_beli
                total_item += jumlah

            #  Insert pembelian dengan faktur dan total
            cur.execute("""
                INSERT INTO pembelian (
                    tanggal, 
                    id_petugas, 
                    id_supplier, 
                    metode_pembayaran, 
                    keterangan,
                    faktur,
                    total_bayar,
                    total_item,
                    total_harga
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """, (
                tanggal_pembelian or tanggal_sekarang, 
                session.get('user_id'),
                supplier_id,
                metode_pembayaran,
                keterangan or None,
                no_faktur,  #  Simpan faktur di tabel pembelian
                total_transaksi,
                total_item,
                total_transaksi
            ))
            
            id_pembelian = cur.lastrowid
            
            for idx, item in enumerate(items, start=1):
                id_detail_awal = int(item["id_detail"])
                harga_beli = int(item.get("harga_beli", 0))
                harga_jual_input = int(item.get("harga_jual", 0))
                margin_input = str(item.get("margin", "")).strip()
                stok_tambah = int(item.get("jumlah", 0))

                # Hitung margin dan harga jual
                margin_persen = 0.0
                if margin_input:
                    cleaned = margin_input.replace("%", "").strip()
                    try:
                        margin_persen = float(cleaned)
                    except:
                        margin_persen = 0.0
                    harga_jual = harga_beli + (harga_beli * margin_persen / 100.0)
                elif harga_jual_input > 0:
                    harga_jual = harga_jual_input
                    margin_persen = ((harga_jual - harga_beli) / harga_beli * 100.0) if harga_beli > 0 else 0.0
                else:
                    harga_jual = harga_beli
                    margin_persen = 0.0

                harga_jual = int(harga_jual)
                margin_persen = round(margin_persen, 2)

                # Ambil kode_barang dan nama_barang
                cur.execute("""
                    SELECT 
                        db.id_barang,
                        b.kode_barang,
                        b.nama_barang,
                        b.satuan,
                        b.id_kategori
                    FROM detail_barang db
                    JOIN barang b ON db.id_barang = b.id_barang
                    WHERE db.id_detail = %s
                """, (id_detail_awal,))
                barang_row = cur.fetchone()
                
                if not barang_row:
                    raise ValueError(f"Item #{idx}: id_detail {id_detail_awal} tidak ditemukan")
                
                id_barang = barang_row["id_barang"]
                kode_barang = barang_row["kode_barang"]
                nama_barang = barang_row["nama_barang"]
                satuan = barang_row["satuan"]
                id_kategori = barang_row["id_kategori"]

                #  INSERT detail baru
                cur.execute("""
                    INSERT INTO detail_barang (id_barang, harga_beli, margin, harga_jual, stok, dibuat_pada)
                    VALUES (%s, %s, %s, %s, %s, %s)
                """, (id_barang, harga_beli, margin_persen, harga_jual, stok_tambah, datetime.now()))
                
                id_detail_final = cur.lastrowid

                #  Simpan detail pembelian DENGAN NO FAKTUR
                cur.execute("""
                    INSERT INTO detail_pembelian (
                        id_pembelian, 
                        id_detail, 
                        faktur,  
                        kode_barang,
                        nama_barang,
                        id_kategori,
                        jumlah, 
                        satuan,
                        harga_beli,
                        harga_jual,
                        margin
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """, (
                    id_pembelian, 
                    id_detail_final, 
                    no_faktur,  #  Simpan no_faktur
                    kode_barang,
                    nama_barang,
                    id_kategori,
                    stok_tambah, 
                    satuan,
                    harga_beli,
                    harga_jual,
                    margin_persen
                ))

                # Sinkronkan harga jual di tabel barang utama jika diperlukan
                sinkron_harga_jual(conn, id_barang)

            conn.commit()
            cur.close()
            conn.close()

            return jsonify({
                "error": False, 
                "message": "✅ Transaksi pembelian berhasil disimpan!", 
                "id_pembelian": id_pembelian,
                "total": total_transaksi,
                "no_faktur": no_faktur,
                "redirect": f"/pembelian/{id_pembelian}/faktur"
            })

        except Exception as e:
            tb = traceback.format_exc()
            print("❌ ERROR PEMBELIAN:")
            print(tb)
            return jsonify({"error": True, "message": str(e), "trace": tb}), 500

    return render_template("pembelian.html", datetime=datetime, nama_petugas=session.get('nama_petugas'))

@app.route("/pembelian/<int:id_pembelian>/faktur", methods=["GET"])
@login_required
@role_required('gudang')
def faktur_pembelian(id_pembelian):
    """Menampilkan faktur pembelian dengan detail barang"""
    try:
        conn = get_db()
        cur = conn.cursor(dictionary=True)
        
        # Ambil data header pembelian
        cur.execute("""
            SELECT 
                p.id_pembelian,
                p.tanggal,
                p.faktur,  
                p.metode_pembayaran,
                p.keterangan,
                p.total_harga,
                s.nama_supplier,
                s.nama_kontak,
                s.alamat AS alamat_supplier,
                s.telepon AS telepon_supplier,
                u.nama_petugas
            FROM pembelian p
            LEFT JOIN supplier s ON p.id_supplier = s.id_supplier
            LEFT JOIN users u ON p.id_petugas = u.id_user
            WHERE p.id_pembelian = %s
        """, (id_pembelian,))
        
        header = cur.fetchone()
        if not header:
            return "Data pembelian tidak ditemukan", 404
        
        # Ambil detail pembelian
        cur.execute("""
            SELECT 
                dp.id_detail_pembelian,
                dp.jumlah,
                dp.harga_beli,
                dp.harga_jual,
                dp.kode_barang,
                dp.nama_barang,
                dp.satuan,
                dp.faktur,
                dp.margin,
                (dp.jumlah * dp.harga_beli) AS subtotal
            FROM detail_pembelian dp
            WHERE dp.id_pembelian = %s
            ORDER BY dp.nama_barang
        """, (id_pembelian,))
        
        items = cur.fetchall()
        
        if not items:
            return "Detail pembelian tidak ditemukan", 404
        
        # ✅ Cek apakah faktur sudah ada di tabel faktur_pembelian
        cur.execute("""
            SELECT id_faktur_pembelian FROM faktur_pembelian 
            WHERE faktur = %s LIMIT 1
        """, (header['faktur'],))
        
        faktur_exist = cur.fetchone()
        
        # Jika faktur belum ada, buat entri baru di tabel faktur_pembelian
        if not faktur_exist:
            # Hitung total
            total_harga = header['total_harga'] or sum(item['subtotal'] for item in items)
            
            # Ambil info supplier
            cur.execute("""
                SELECT 
                    nama_supplier,
                    nama_kontak,
                    telepon,
                    alamat
                FROM supplier s
                JOIN pembelian p ON s.id_supplier = p.id_supplier
                WHERE p.id_pembelian = %s
            """, (id_pembelian,))
            
            supplier_info = cur.fetchone()
            
            # PERBAIKAN: Gunakan tanggal dari transaksi pembelian, bukan NOW()
            tanggal_faktur = header['tanggal'] or datetime.now()
            
            # Buat faktur di tabel faktur_pembelian
            cur.execute("""
                INSERT INTO faktur_pembelian (
                    faktur,
                    id_pembelian,
                    id_supplier,
                    nama_supplier,
                    nama_kontak,
                    telepon_supplier,
                    alamat_supplier,
                    tanggal_faktur,  # PERBAIKAN: gunakan tanggal transaksi
                    subtotal,
                    grand_total,
                    metode_pembayaran,
                    status_pembayaran,
                    id_petugas,
                    nama_petugas,
                    dibuat_pada  # PERBAIKAN: ini akan otomatis NOW() dari MySQL
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """, (
                header['faktur'],
                id_pembelian,
                header.get('id_supplier'),
                supplier_info['nama_supplier'] if supplier_info else header['nama_supplier'],
                supplier_info['nama_kontak'] if supplier_info else '-',
                supplier_info['telepon'] if supplier_info else header['telepon_supplier'],
                supplier_info['alamat'] if supplier_info else header['alamat_supplier'],
                tanggal_faktur,  # PERBAIKAN: tanggal dari transaksi
                total_harga,
                total_harga,
                header['metode_pembayaran'],
                'lunas',
                session.get('user_id'),
                session.get('nama_petugas'),
                tanggal_faktur  # PERBAIKAN: dibuat_pada juga sama dengan tanggal transaksi
            ))
            
            conn.commit()
        
        # Hitung total untuk ditampilkan
        total = sum(item['subtotal'] for item in items)
        
        # Format tanggal untuk tampilan
        if header['tanggal']:
            if isinstance(header['tanggal'], str):
                try:
                    header['tanggal_formatted'] = datetime.strptime(header['tanggal'], '%Y-%m-%d').strftime('%d/%m/%Y')
                except:
                    header['tanggal_formatted'] = header['tanggal']
            else:
                header['tanggal_formatted'] = header['tanggal'].strftime('%d/%m/%Y')
        else:
            header['tanggal_formatted'] = "-"
        
        cur.close()
        conn.close()
        
        return render_template(
            "faktur_pembelian.html",
            header=header,
            items=items,
            total=total,
            no_faktur=header['faktur'],
            datetime=datetime,
            id_pembelian=id_pembelian
        )
        
    except Exception as e:
        print(f"Error: {str(e)}")
        return f"Terjadi kesalahan: {str(e)}", 500

# ===============================
# ===== API SAVE PURCHASE =======
# ===============================
@app.route("/api/save-purchase", methods=["POST"])
@login_required
def api_save_purchase():
    """API untuk menyimpan pembelian dari sistem pembelian baru"""
    try:
        data = request.get_json(force=True)
        
        # Data yang diperlukan dari frontend
        tanggal_pembelian = data.get("tanggal_pembelian")
        metode_pembayaran = data.get("metode_pembayaran", "Tunai")
        keterangan = data.get("keterangan", "").strip()
        no_faktur = data.get("no_faktur", "").strip()
        items = data.get("items", [])
        supplier_id = data.get("supplier_id")
        supplier_nama = data.get("supplier_nama", "").strip()
        total = float(data.get("total", 0))
        total_item = int(data.get("total_item", 0))
        jumlah_barang = int(data.get("jumlah_barang", 0))

        if not items:
            return jsonify({"error": True, "message": "Tidak ada barang dalam pembelian!"}), 400

        if not tanggal_pembelian:
            return jsonify({"error": True, "message": "Tanggal pembelian harus diisi!"}), 400

        conn = get_db()
        cur = conn.cursor(dictionary=True)

        # Jika tidak ada supplier dipilih, cari supplier umum
        if not supplier_id:
            # Cari supplier dengan nama "Supplier Umum"
            cur.execute("""
                SELECT id_supplier FROM supplier 
                WHERE LOWER(nama_supplier) LIKE '%umum%' 
                AND status = 'aktif'
                LIMIT 1
            """)
            supplier_umum = cur.fetchone()
            
            if supplier_umum:
                supplier_id = supplier_umum["id_supplier"]
                # Ambil nama supplier
                cur.execute("SELECT nama_supplier FROM supplier WHERE id_supplier = %s", (supplier_id,))
                supplier_data = cur.fetchone()
                supplier_nama = supplier_data.get('nama_supplier', 'Supplier Umum')
            else:
                # Buat supplier umum jika tidak ada
                kode_supplier = f"SUP-UMUM-{datetime.now().strftime('%y%m%d')}"
                cur.execute("""
                    INSERT INTO supplier (
                        kode_supplier, nama_supplier, nama_kontak, 
                        telepon, email, alamat, keterangan, status, 
                        dibuat_pada
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                """, (
                    kode_supplier,
                    'Supplier Umum',
                    '-',
                    '-',
                    '-',
                    '-',
                    'Supplier default untuk transaksi tanpa pilihan',
                    'aktif',
                    datetime.now()
                ))
                supplier_id = cur.lastrowid
                supplier_nama = 'Supplier Umum'
                conn.commit()

        # Generate faktur jika kosong
        if not no_faktur or no_faktur == 'Auto Generate':
            no_faktur = f"BP{datetime.now().strftime('%y%m%d%H%M%S')}"

        # Insert pembelian
        cur.execute("""
            INSERT INTO pembelian (
                tanggal, 
                id_petugas, 
                id_supplier, 
                metode_pembayaran, 
                keterangan,
                faktur,
                total_bayar,
                total_item,
                total_harga
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
        """, (
            tanggal_pembelian,
            session.get('user_id'),
            supplier_id,
            metode_pembayaran,
            keterangan or None,
            no_faktur,
            total,
            total_item,
            total
        ))
        
        id_pembelian = cur.lastrowid
        
        # Proses setiap item
        for idx, item in enumerate(items, start=1):
            id_detail = int(item.get("id_detail", 0))
            harga_beli = int(item.get("harga_beli", 0))
            harga_jual = int(item.get("harga_jual", 0))
            margin = float(item.get("margin", 0))
            jumlah = int(item.get("jumlah", 0))
            kode_barang = item.get("kode_barang", "").strip()
            nama_barang = item.get("nama_barang", "").strip()
            
            if not kode_barang or not nama_barang:
                # Cari data barang dari id_detail
                cur.execute("""
                    SELECT 
                        b.kode_barang,
                        b.nama_barang,
                        b.satuan,
                        b.id_kategori,
                        b.id_supplier as barang_supplier
                    FROM detail_barang db
                    JOIN barang b ON db.id_barang = b.id_barang
                    WHERE db.id_detail = %s
                """, (id_detail,))
                barang_data = cur.fetchone()
                
                if barang_data:
                    kode_barang = barang_data['kode_barang']
                    nama_barang = barang_data['nama_barang']
                    satuan = barang_data.get('satuan', 'pcs')
                    id_kategori = barang_data.get('id_kategori')
                    id_barang_supplier = barang_data.get('barang_supplier')
                else:
                    # Jika tidak ditemukan, gunakan default
                    kode_barang = f"ITEM-{id_detail}"
                    nama_barang = f"Barang {id_detail}"
                    satuan = 'pcs'
                    id_kategori = None
                    id_barang_supplier = supplier_id
            else:
                # Ambil info barang dari kode_barang
                cur.execute("""
                    SELECT 
                        id_barang,
                        satuan,
                        id_kategori,
                        id_supplier as barang_supplier
                    FROM barang 
                    WHERE kode_barang = %s
                """, (kode_barang,))
                barang_data = cur.fetchone()
                
                if barang_data:
                    satuan = barang_data.get('satuan', 'pcs')
                    id_kategori = barang_data.get('id_kategori')
                    id_barang = barang_data['id_barang']
                    id_barang_supplier = barang_data.get('barang_supplier')
                else:
                    # Buat barang baru jika tidak ditemukan
                    satuan = 'pcs'
                    id_kategori = None
                    id_barang_supplier = supplier_id
                    
                    # Buat barang baru
                    cur.execute("""
                        INSERT INTO barang (kode_barang, nama_barang, satuan, id_kategori, id_supplier)
                        VALUES (%s, %s, %s, %s, %s)
                    """, (kode_barang, nama_barang, satuan, id_kategori, id_barang_supplier))
                    id_barang = cur.lastrowid
                    conn.commit()
            
            # Buat detail barang baru dengan harga baru
            cur.execute("""
                INSERT INTO detail_barang (id_barang, harga_beli, margin, harga_jual, stok, dibuat_pada)
                VALUES (%s, %s, %s, %s, %s, %s)
            """, (id_barang, harga_beli, margin, harga_jual, jumlah, datetime.now()))
            
            new_id_detail = cur.lastrowid
            
            # Insert ke detail_pembelian
            cur.execute("""
                INSERT INTO detail_pembelian (
                    id_pembelian, 
                    id_detail, 
                    faktur,  
                    kode_barang,
                    nama_barang,
                    id_kategori,
                    jumlah, 
                    satuan,
                    harga_beli,
                    harga_jual,
                    margin
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """, (
                id_pembelian, 
                new_id_detail, 
                no_faktur,
                kode_barang,
                nama_barang,
                id_kategori,
                jumlah, 
                satuan or 'pcs',
                harga_beli,
                harga_jual,
                margin
            ))
            
            # Sinkronkan harga jual
            sinkron_harga_jual(conn, id_barang)
        
        # Update total di tabel pembelian (sebagai double-check)
        cur.execute("""
            UPDATE pembelian 
            SET total_bayar = %s, total_harga = %s
            WHERE id_pembelian = %s
        """, (total, total, id_pembelian))
        
        conn.commit()
        cur.close()
        conn.close()
        
        return jsonify({
            "error": False,
            "message": "✅ Pembelian berhasil disimpan!",
            "id_pembelian": id_pembelian,
            "no_faktur": no_faktur,
            "total": total,
            "itemCount": len(items)
        })
        
    except Exception as e:
        tb = traceback.format_exc()
        print("❌ ERROR SAVE PURCHASE API:")
        print(tb)
        return jsonify({"error": True, "message": str(e), "trace": tb}), 500

# ===============================
# ===== API SEARCH PRODUCTS FOR PURCHASE =====
# ===============================
@app.route("/api/search-products-pembelian", methods=["GET"])
@login_required
def api_search_products_pembelian():
    """API untuk mencari produk khusus untuk pembelian (termasuk yang stok 0)"""
    try:
        query = request.args.get('q', '').strip()
        
        if not query:
            return jsonify([])
        
        conn = get_db()
        cur = conn.cursor(dictionary=True)
        
        cur.execute("""
            SELECT 
                db.id_detail,
                b.kode_barang,
                b.nama_barang,
                db.harga_jual,
                db.harga_beli,
                db.margin,
                db.stok,
                b.satuan
            FROM detail_barang db
            JOIN barang b ON db.id_barang = b.id_barang
            WHERE (b.kode_barang LIKE %s OR b.nama_barang LIKE %s OR b.barcode LIKE %s)
            AND db.id_detail = (
                SELECT d2.id_detail
                FROM detail_barang d2
                WHERE d2.id_barang = db.id_barang
                ORDER BY d2.harga_beli DESC, d2.dibuat_pada DESC
                LIMIT 1
            )
            ORDER BY b.nama_barang
            LIMIT 10
        """, (f"%{query}%", f"%{query}%", f"%{query}%"))
        
        products = cur.fetchall()
        cur.close()
        conn.close()
        
        return jsonify(products)
        
    except Exception as e:
        print(f"Error search products pembelian: {e}")
        return jsonify([])

# ===============================
# ===== API GET PRODUCT FOR PURCHASE =====
# ===============================
@app.route("/api/get-product-pembelian/<int:id_detail>", methods=["GET"])
@login_required
def api_get_product_pembelian(id_detail):
    """API untuk mendapatkan detail produk untuk pembelian"""
    try:
        conn = get_db()
        cur = conn.cursor(dictionary=True)
        
        cur.execute("""
            SELECT 
                db.id_detail,
                b.kode_barang,
                b.nama_barang,
                db.harga_jual,
                db.harga_beli,
                db.margin,
                db.stok,
                b.satuan,
                b.id_kategori
            FROM detail_barang db
            JOIN barang b ON db.id_barang = b.id_barang
            WHERE db.id_detail = %s
        """, (id_detail,))
        
        product = cur.fetchone()
        cur.close()
        conn.close()
        
        if not product:
            return jsonify({"error": True, "message": "Produk tidak ditemukan"}), 404
        
        return jsonify(product)
        
    except Exception as e:
        print(f"Error get product pembelian: {e}")
        return jsonify({"error": True, "message": str(e)}), 500

# ===============================
# ===== API SEARCH SUPPLIER =====
# ===============================
@app.route("/api/search-supplier", methods=["GET"])
@login_required
def api_search_supplier():
    """API untuk mencari supplier"""
    try:
        query = request.args.get('q', '').strip()
        
        conn = get_db()
        cur = conn.cursor(dictionary=True)
        
        if query:
            cur.execute("""
                SELECT 
                    id_supplier,
                    kode_supplier,
                    nama_supplier,
                    nama_kontak,
                    telepon,
                    email,
                    alamat
                FROM supplier
                WHERE (nama_supplier LIKE %s OR kode_supplier LIKE %s OR nama_kontak LIKE %s)
                AND status = 'aktif'
                ORDER BY nama_supplier
                LIMIT 10
            """, (f"%{query}%", f"%{query}%", f"%{query}%"))
        else:
            cur.execute("""
                SELECT 
                    id_supplier,
                    kode_supplier,
                    nama_supplier,
                    nama_kontak,
                    telepon,
                    email,
                    alamat
                FROM supplier
                WHERE status = 'aktif'
                ORDER BY nama_supplier
                LIMIT 10
            """)
        
        suppliers = cur.fetchall()
        cur.close()
        conn.close()
        
        return jsonify({
            "error": False,
            "suppliers": suppliers
        })
        
    except Exception as e:
        print(f"Error search supplier: {e}")
        return jsonify({"error": True, "message": str(e)}), 500
        
# ===============================
# ===== Harga Beli Tertinggi ========
# ===============================
@app.route("/get_harga_beli_tertinggi/<kode_barang>")
@login_required
def get_harga_beli_tertinggi(kode_barang):
    try:
        conn = get_db()
        cur = conn.cursor(dictionary=True)
        
        # Ambil id_barang berdasarkan kode_barang
        cur.execute("SELECT id_barang FROM barang WHERE kode_barang = %s", (kode_barang,))
        barang = cur.fetchone()
        
        if not barang:
            return jsonify({"error": True, "message": "Barang tidak ditemukan"})
        
        id_barang = barang["id_barang"]
        
        # Ambil harga beli tertinggi dari detail_barang untuk barang ini
        cur.execute("""
            SELECT MAX(harga_beli) as harga_beli_tertinggi
            FROM detail_barang 
            WHERE id_barang = %s
        """, (id_barang,))
        
        result = cur.fetchone()
        harga_beli_tertinggi = result["harga_beli_tertinggi"] if result["harga_beli_tertinggi"] else 0
        
        # Ambil harga jual tertinggi dari detail_barang untuk barang ini
        cur.execute("""
            SELECT MAX(harga_jual) as harga_jual_tertinggi
            FROM detail_barang 
            WHERE id_barang = %s
        """, (id_barang,))
        
        result_jual = cur.fetchone()
        harga_jual_tertinggi = result_jual["harga_jual_tertinggi"] if result_jual["harga_jual_tertinggi"] else 0
        
        cur.close()
        conn.close()
        
        return jsonify({
            "error": False,
            "harga_beli_tertinggi": harga_beli_tertinggi,
            "harga_jual_tertinggi": harga_jual_tertinggi,
            "id_barang": id_barang
        })
        
    except Exception as e:
        print(f"Error getting harga beli tertinggi: {str(e)}")
        return jsonify({"error": True, "message": str(e)})


# ===============================
# ===== Ambil Harga Terakhir ========
# ===============================
@app.route("/get_harga_terakhir/<kode_barang>")
@login_required
def get_harga_terakhir(kode_barang):
    try:
        conn = get_db()
        cur = conn.cursor(dictionary=True)
        
        # Ambil id_barang berdasarkan kode_barang
        cur.execute("SELECT id_barang FROM barang WHERE kode_barang = %s", (kode_barang,))
        barang = cur.fetchone()
        
        if not barang:
            return jsonify({"error": True, "message": "Barang tidak ditemukan"})
        
        id_barang = barang["id_barang"]
        
        # Ambil data harga terakhir dari detail_barang untuk barang ini
        cur.execute("""
            SELECT harga_beli, harga_jual, margin, stok
            FROM detail_barang 
            WHERE id_barang = %s
            ORDER BY dibuat_pada DESC, id_detail DESC
            LIMIT 1
        """, (id_barang,))
        
        result = cur.fetchone()
        
        cur.close()
        conn.close()
        
        if result:
            return jsonify({
                "error": False,
                "harga_beli": result["harga_beli"],
                "harga_jual": result["harga_jual"],
                "margin": result["margin"],
                "stok": result["stok"]
            })
        else:
            return jsonify({
                "error": False,
                "harga_beli": 0,
                "harga_jual": 0,
                "margin": 0,
                "stok": 0
            })
        
    except Exception as e:
        print(f"Error getting harga terakhir: {str(e)}")
        return jsonify({"error": True, "message": str(e)})

# ===============================
# ===== Lihat riwayat faktur ====
# ===============================
# Ganti fungsi faktur_history di app.py (baris ~1376)

@app.route("/faktur/history")
@login_required
def faktur_history():
    tipe = request.args.get("tipe", "penjualan")  # Default to penjualan
    
    try:
        conn = mysql.connector.connect(
            host='127.0.0.1',
            port=8889,
            user='root',
            password='root',
            database='kasir_koperasi',
            charset='utf8mb4'
        )
        
        cur = conn.cursor(dictionary=True)
        
        # Query detail untuk penjualan dengan total dari detail_penjualan
        if tipe == "penjualan":
            cur.execute("""
                SELECT 
                    fp.id_faktur_penjualan as id_faktur,
                    'penjualan' as tipe,
                    fp.faktur as nomor_faktur,
                    fp.tanggal_faktur as tanggal,
                    fp.nama_customer as pelanggan,
                    fp.nomor_telepon as telepon,
                    COALESCE((
                        SELECT SUM(dp.total)
                        FROM detail_penjualan dp
                        WHERE dp.id_penjualan = fp.id_penjualan
                    ), 0) as total,
                    fp.status_pembayaran,
                    fp.metode_pembayaran,
                    fp.nama_petugas as petugas,
                    fp.dibuat_pada as created_at
                FROM faktur_penjualan fp
                ORDER BY fp.tanggal_faktur DESC
            """)
            
        elif tipe == "pembelian":
            cur.execute("""
                SELECT 
                    fb.id_faktur_pembelian as id_faktur,
                    'pembelian' as tipe,
                    fb.faktur as nomor_faktur,
                    fb.tanggal_faktur as tanggal,
                    fb.nama_supplier as pelanggan,
                    fb.telepon_supplier as telepon,
                    fb.grand_total as total,
                    fb.status_pembayaran,
                    fb.metode_pembayaran,
                    fb.nama_petugas as petugas,
                    fb.dibuat_pada as created_at
                FROM faktur_pembelian fb
                ORDER BY fb.tanggal_faktur DESC
            """)
        else:
            # Ambil semua - gabung penjualan dan pembelian dengan calculation yang benar
            cur.execute("""
                SELECT 
                    fp.id_faktur_penjualan as id_faktur,
                    'penjualan' as tipe,
                    fp.faktur as nomor_faktur,
                    fp.tanggal_faktur as tanggal,
                    fp.nama_customer as pelanggan,
                    fp.nomor_telepon as telepon,
                    COALESCE((
                        SELECT SUM(dp.total)
                        FROM detail_penjualan dp
                        WHERE dp.id_penjualan = fp.id_penjualan
                    ), 0) as total,
                    fp.status_pembayaran,
                    fp.metode_pembayaran,
                    fp.nama_petugas as petugas,
                    fp.dibuat_pada as created_at
                FROM faktur_penjualan fp
                UNION ALL
                SELECT 
                    fb.id_faktur_pembelian as id_faktur,
                    'pembelian' as tipe,
                    fb.faktur as nomor_faktur,
                    fb.tanggal_faktur as tanggal,
                    fb.nama_supplier as pelanggan,
                    fb.telepon_supplier as telepon,
                    fb.grand_total as total,
                    fb.status_pembayaran,
                    fb.metode_pembayaran,
                    fb.nama_petugas as petugas,
                    fb.dibuat_pada as created_at
                FROM faktur_pembelian fb
                ORDER BY tanggal DESC
            """)
        
        rows = cur.fetchall()
        
        
        # Hitung statistik
        total_pembelian = 0
        total_penjualan = 0
        total_nilai_penjualan = 0
        total_nilai_pembelian = 0
        total_faktur = len(rows)
        
        # Jika ada data, hitung statistik
        for r in rows:
            # Format tanggal
            if isinstance(r.get("tanggal"), datetime):
                r["tanggal"] = r["tanggal"].strftime("%d/%m/%Y %H:%M:%S")
            if isinstance(r.get("created_at"), datetime):
                r["created_at"] = r["created_at"].strftime("%d/%m/%Y %H:%M:%S")
            
            # Format total
            if r.get("total"):
                try:
                    r["total"] = float(r["total"])
                    # Hitung berdasarkan tipe
                    if r.get("tipe") == "penjualan":
                        total_nilai_penjualan += r["total"]
                    elif r.get("tipe") == "pembelian":
                        total_nilai_pembelian += r["total"]
                except:
                    r["total"] = 0
            else:
                r["total"] = 0
            
            # Hitung tipe faktur untuk filter cards
            if r.get("tipe") == "pembelian":
                total_pembelian += 1
            elif r.get("tipe") == "penjualan":
                total_penjualan += 1
        
        # Hitung total faktur untuk filter "Semua"
        total_semua = total_pembelian + total_penjualan
        
        cur.close()
        conn.close()
        
        return render_template("faktur_history.html", 
                              fakturs=rows, 
                              tipe_filter=tipe, 
                              nama_petugas=session.get('nama_petugas'),
                              total_pembelian=total_pembelian,
                              total_penjualan=total_penjualan,
                              total_semua=total_semua,
                              total_nilai_penjualan=total_nilai_penjualan,
                              total_nilai_pembelian=total_nilai_pembelian)
        
    except mysql.connector.Error as err:
        print(f"Database Error: {err}")
        return render_template("faktur_history.html", 
                              fakturs=[], 
                              tipe_filter=tipe, 
                              nama_petugas=session.get('nama_petugas'),
                              total_pembelian=0,
                              total_penjualan=0,
                              total_semua=0,
                              total_nilai_penjualan=0,
                              total_nilai_pembelian=0)
    except Exception as e:
        print(f"General Error: {e}")
        return render_template("faktur_history.html", 
                              fakturs=[], 
                              tipe_filter=tipe, 
                              nama_petugas=session.get('nama_petugas'),
                              total_pembelian=0,
                              total_penjualan=0,
                              total_semua=0,
                              total_nilai_penjualan=0,
                              total_nilai_pembelian=0)

@app.route("/faktur/view/<string:nomor_faktur>")
@login_required
def lihat_faktur(nomor_faktur):
    try:
        import mysql.connector
        
        conn = mysql.connector.connect(
            host='127.0.0.1',
            port=8889,
            user='root',
            password='root',
            database='kasir_koperasi',
            charset='utf8mb4'
        )
        
        cur = conn.cursor(dictionary=True)
        
        # ✅ PERBAIKAN: Tambahkan COLLATE
        if nomor_faktur.startswith('JP'):
            tipe = 'penjualan'
            cur.execute("""
                SELECT 
                    'penjualan' as tipe,
                    fp.faktur as nomor_faktur,
                    fp.tanggal_faktur as tanggal,
                    fp.nama_customer as pelanggan,
                    fp.nomor_telepon as telepon,
                    fp.subtotal,
                    fp.total_diskon,
                    fp.pajak,
                    fp.grand_total as total,
                    fp.status_pembayaran,
                    fp.metode_pembayaran,
                    fp.nama_petugas as petugas,
                    fp.html_content as html,
                    c.alamat as alamat_pelanggan
                FROM faktur_penjualan fp
                LEFT JOIN customer c ON fp.id_customer = c.id_customer
                WHERE fp.faktur COLLATE utf8mb4_unicode_ci = %s COLLATE utf8mb4_unicode_ci
            """, (nomor_faktur,))
            
            faktur = cur.fetchone()
            
            if faktur:
                cur.execute("""
                    SELECT 
                        dp.kode_barang,
                        b.nama_barang,
                        dp.jumlah,
                        dp.harga_jual,
                        dp.subtotal,
                        dp.diskon
                    FROM detail_penjualan dp
                    JOIN barang b ON dp.kode_barang COLLATE utf8mb4_unicode_ci = b.kode_barang COLLATE utf8mb4_unicode_ci
                    WHERE dp.faktur COLLATE utf8mb4_unicode_ci = %s COLLATE utf8mb4_unicode_ci
                """, (nomor_faktur,))
                
        else:  # faktur pembelian
            tipe = 'pembelian'
            cur.execute("""
                SELECT 
                    'pembelian' as tipe,
                    fp.faktur as nomor_faktur,
                    fp.tanggal_faktur as tanggal,
                    fp.nama_supplier as pelanggan,
                    fp.telepon_supplier as telepon,
                    fp.subtotal,
                    fp.total_diskon,
                    fp.pajak,
                    fp.grand_total as total,
                    fp.status_pembayaran,
                    fp.metode_pembayaran,
                    fp.nama_petugas as petugas,
                    fp.html_content as html,
                    s.alamat as alamat_pelanggan
                FROM faktur_pembelian fp
                LEFT JOIN supplier s ON fp.id_supplier = s.id_supplier
                WHERE fp.faktur COLLATE utf8mb4_unicode_ci = %s COLLATE utf8mb4_unicode_ci
            """, (nomor_faktur,))
            
            faktur = cur.fetchone()
            
            if faktur:
                cur.execute("""
                    SELECT 
                        dp.kode_barang,
                        b.nama_barang,
                        dp.jumlah,
                        dp.harga_beli as harga_jual,
                        (dp.jumlah * dp.harga_beli) as subtotal,
                        dp.satuan,
                        '0' as diskon
                    FROM detail_pembelian dp
                    JOIN barang b ON dp.kode_barang COLLATE utf8mb4_unicode_ci = b.kode_barang COLLATE utf8mb4_unicode_ci
                    WHERE dp.faktur COLLATE utf8mb4_unicode_ci = %s COLLATE utf8mb4_unicode_ci
                """, (nomor_faktur,))
        
        # ... (sisa kode tetap sama)
        
        if not faktur:
            cur.close()
            conn.close()
            return "Faktur tidak ditemukan", 404
        
        items = cur.fetchall()
        cur.close()
        conn.close()
        
        # Jika ada HTML content, langsung return
        if faktur.get("html"):
            return faktur["html"]
        
        # Format tanggal
        if isinstance(faktur.get("tanggal"), datetime):
            faktur["tanggal"] = faktur["tanggal"].strftime("%d/%m/%Y %H:%M:%S")
        
        # Format total dan subtotal
        faktur["subtotal"] = float(faktur["subtotal"]) if faktur["subtotal"] else 0
        faktur["total_diskon"] = float(faktur["total_diskon"]) if faktur.get("total_diskon") else 0
        faktur["pajak"] = float(faktur["pajak"]) if faktur.get("pajak") else 0
        faktur["total"] = float(faktur["total"]) if faktur.get("total") else 0
        
        # Format items
        formatted_items = []
        for item in items:
            formatted_item = {
                "kode_barang": item["kode_barang"],
                "nama_barang": item["nama_barang"],
                "jumlah": item["jumlah"],
                "harga": float(item["harga_jual"]) if item.get("harga_jual") else 0,
                "subtotal": float(item["subtotal"]) if item.get("subtotal") else 0,
                "diskon": float(item.get("diskon", 0)) if item.get("diskon") else 0,
                "satuan": item.get("satuan", "pcs")
            }
            formatted_items.append(formatted_item)
        
        # Render template
        return render_template("faktur.html", 
                             tipe=faktur["tipe"],
                             nomor_faktur=faktur["nomor_faktur"], 
                             tanggal=faktur["tanggal"], 
                             pelanggan=faktur["pelanggan"],
                             telepon=faktur["telepon"],
                             alamat=faktur.get("alamat_pelanggan", ""),
                             subtotal=faktur["subtotal"],
                             total_diskon=faktur["total_diskon"],
                             pajak=faktur["pajak"],
                             total=faktur["total"],
                             status_pembayaran=faktur["status_pembayaran"],
                             metode_pembayaran=faktur["metode_pembayaran"],
                             petugas=faktur["petugas"],
                             items=formatted_items,
                             nama_petugas=session.get('nama_petugas'))
                             
    except mysql.connector.Error as err:
        print(f"Database Error: {err}")
        return render_template("error.html", 
                             error_message=f"Database Error: {err}",
                             nama_petugas=session.get('nama_petugas')), 500
    except Exception as e:
        print(f"General Error: {e}")
        return render_template("error.html", 
                             error_message=f"Error: {e}",
                             nama_petugas=session.get('nama_petugas')), 500

# ===============================
# ===== Detail Faktur Penjualan =
# ===============================
@app.route("/faktur/detail/penjualan/<string:nomor_faktur>")
@login_required
def detail_faktur_penjualan(nomor_faktur):
    try:
        import mysql.connector
        
        conn = mysql.connector.connect(
            host='127.0.0.1',
            port=8889,
            user='root',
            password='root',
            database='kasir_koperasi',
            charset='utf8mb4'
        )
        
        cur = conn.cursor(dictionary=True)
        
        # Ambil data faktur penjualan
        cur.execute("""
            SELECT 
                fp.faktur as nomor_faktur,
                fp.tanggal_faktur as tanggal,
                fp.nama_customer as pelanggan,
                fp.nomor_telepon as telepon,
                fp.subtotal,
                fp.total_diskon,
                fp.pajak,
                fp.grand_total as total,
                fp.status_pembayaran,
                fp.metode_pembayaran,
                fp.nama_petugas as petugas,
                fp.html_content as html,
                c.alamat as alamat_pelanggan,
                c.no_anggota
            FROM faktur_penjualan fp
            LEFT JOIN customer c ON fp.id_customer = c.id_customer
            WHERE fp.faktur = %s
        """, (nomor_faktur,))
        
        faktur = cur.fetchone()
        
        if not faktur:
            cur.close()
            conn.close()
            return "Faktur tidak ditemukan", 404
        
        # AMBIL DETAIL PENJUALAN DENGAN QUERY YANG BENAR - TAMBAHKAN JOIN KE BARANG
        cur.execute("""
            SELECT 
                dp.kode_barang,
                COALESCE(b.nama_barang, 'Barang Tidak Ditemukan') as nama_barang,
                dp.jumlah,
                dp.harga_jual,
                dp.subtotal,
                dp.diskon,
                dp.total,
                COALESCE(db.harga_beli, 0) as harga_beli,
                COALESCE(b.satuan, 'pcs') as satuan
            FROM detail_penjualan dp
            LEFT JOIN barang b ON dp.kode_barang = b.kode_barang
            LEFT JOIN detail_barang db ON dp.id_detail = db.id_detail
            WHERE dp.faktur = %s
        """, (nomor_faktur,))
        
        items = cur.fetchall()
        cur.close()
        conn.close()
        
        # Jika ada HTML content yang sudah tersimpan
        if faktur.get("html"):
            return faktur["html"]
        
        # Format tanggal
        from datetime import datetime
        if isinstance(faktur.get("tanggal"), datetime):
            faktur["tanggal"] = faktur["tanggal"].strftime("%d/%m/%Y %H:%M:%S")
        
        # Format items sesuai dengan yang dibutuhkan template
        formatted_items = []
        total_harga_beli = 0
        
        for item in items:
            subtotal = float(item["subtotal"]) if item.get("subtotal") else 0
            harga_beli = float(item["harga_beli"]) if item.get("harga_beli") else 0
            jumlah = item["jumlah"]
            diskon = float(item["diskon"]) if item.get("diskon") else 0
            
            # Hitung persentase diskon jika ada
            diskon_persen = 0
            if subtotal > 0 and diskon > 0:
                diskon_persen = round((diskon / subtotal) * 100, 2)
            
            formatted_item = {
                "kode_barang": item["kode_barang"],
                "nama_barang": item["nama_barang"] if item.get("nama_barang") else f"Barang {item['kode_barang']}",
                "jumlah": jumlah,
                "harga": float(item["harga_jual"]) if item.get("harga_jual") else 0,
                "subtotal": subtotal,
                "diskon": diskon_persen,  # Simpan sebagai persentase untuk template
                "satuan": item.get("satuan", "pcs"),
                "total_diskon": diskon  # Simpan nilai diskon sebenarnya
            }
            formatted_items.append(formatted_item)
            total_harga_beli += harga_beli * jumlah
        
        # Hitung profit/laba
        total_jual = float(faktur.get("total", 0))
        profit = total_jual - total_harga_beli
        
        # Render template faktur.html
        return render_template("faktur.html", 
                             tipe="penjualan",
                             nomor_faktur=faktur["nomor_faktur"], 
                             tanggal=faktur["tanggal"], 
                             pelanggan=faktur["pelanggan"],
                             telepon=faktur["telepon"],
                             alamat=faktur.get("alamat_pelanggan", ""),
                             no_anggota=faktur.get("no_anggota", ""),
                             subtotal=float(faktur.get("subtotal", 0)),
                             total_diskon=float(faktur.get("total_diskon", 0)),
                             pajak=float(faktur.get("pajak", 0)),
                             total=total_jual,
                             status_pembayaran=faktur.get("status_pembayaran", "lunas"),
                             metode_pembayaran=faktur.get("metode_pembayaran", "Tunai"),
                             petugas=faktur.get("petugas", ""),
                             nama_petugas=session.get('nama_petugas', faktur.get("petugas", "")),
                             items=formatted_items,
                             total_harga_beli=total_harga_beli,
                             profit=profit)
                             
    except Exception as e:
        print(f"Error: {e}")
        import traceback
        traceback.print_exc()
        return f"Error: {e}", 500

# ===============================
# ===== Detail Faktur Pembelian =
# ===============================
@app.route("/faktur/detail/pembelian/<string:nomor_faktur>")
@login_required
def detail_faktur_pembelian(nomor_faktur):
    try:
        import mysql.connector
        
        conn = mysql.connector.connect(
            host='127.0.0.1',
            port=8889,
            user='root',
            password='root',
            database='kasir_koperasi',
            charset='utf8mb4'
        )
        
        cur = conn.cursor(dictionary=True)
        
        # Ambil data faktur pembelian
        cur.execute("""
            SELECT 
                fp.faktur as nomor_faktur,
                fp.tanggal_faktur as tanggal,
                fp.nama_supplier as pelanggan,
                fp.telepon_supplier as telepon,
                fp.subtotal,
                fp.total_diskon,
                fp.pajak,
                fp.grand_total as total,
                fp.status_pembayaran,
                fp.metode_pembayaran,
                fp.nama_petugas as petugas,
                fp.html_content as html,
                s.alamat as alamat_pelanggan,
                s.kode_supplier
            FROM faktur_pembelian fp
            LEFT JOIN supplier s ON fp.id_supplier = s.id_supplier
            WHERE fp.faktur = %s
        """, (nomor_faktur,))
        
        faktur = cur.fetchone()
        
        if not faktur:
            cur.close()
            conn.close()
            return "Faktur tidak ditemukan", 404
        
        # AMBIL DETAIL PEMBELIAN - SOLUSI MASALAH DUPLIKAT
        # Perbaikan: Gunakan DISTINCT untuk menghindari duplikat data
        cur.execute("""
            SELECT DISTINCT
                dp.kode_barang,
                b.nama_barang,
                dp.jumlah,
                dp.harga_beli,
                (dp.jumlah * dp.harga_beli) as subtotal,
                dp.satuan
            FROM detail_pembelian dp
            JOIN barang b ON dp.kode_barang = b.kode_barang
            WHERE dp.faktur = %s
            AND dp.id_detail_pembelian = (
                SELECT MIN(id_detail_pembelian)
                FROM detail_pembelian
                WHERE faktur = %s 
                AND kode_barang = dp.kode_barang
            )
            ORDER BY dp.id_detail_pembelian
        """, (nomor_faktur, nomor_faktur))
        
        items = cur.fetchall()
        
        # HITUNG ULANG SUBTOTAL DAN TOTAL DARI ITEMS
        subtotal_calculated = 0
        for item in items:
            subtotal_item = float(item["subtotal"]) if item.get("subtotal") else 0
            subtotal_calculated += subtotal_item
        
        # Cek jika ada diskrepansi antara data faktur dan items
        subtotal_db = float(faktur.get("subtotal", 0))
        if abs(subtotal_db - subtotal_calculated) > 1:
            # Gunakan yang dihitung dari items karena lebih akurat
            subtotal_to_use = subtotal_calculated
        else:
            subtotal_to_use = subtotal_db
        
        # Hitung ulang grand total
        total_diskon = float(faktur.get("total_diskon", 0))
        pajak = float(faktur.get("pajak", 0))
        grand_total_calculated = subtotal_to_use - total_diskon + pajak
        
        # Bandingkan dengan total di database
        total_db = float(faktur.get("total", 0))
        if abs(total_db - grand_total_calculated) > 1:
            # Gunakan yang dihitung
            total_to_use = grand_total_calculated
        else:
            total_to_use = total_db
        
        cur.close()
        conn.close()
        
        # Jika ada HTML content
        if faktur.get("html"):
            return faktur["html"]
        
        # Format data
        from datetime import datetime
        if isinstance(faktur.get("tanggal"), datetime):
            faktur["tanggal"] = faktur["tanggal"].strftime("%d/%m/%Y %H:%M:%S")
        
        # Format items
        formatted_items = []
        for item in items:
            jumlah = int(item["jumlah"]) if item.get("jumlah") else 0
            harga_beli = float(item["harga_beli"]) if item.get("harga_beli") else 0
            subtotal_item = float(item["subtotal"]) if item.get("subtotal") else (jumlah * harga_beli)
            
            formatted_item = {
                "kode_barang": item["kode_barang"],
                "nama_barang": item["nama_barang"],
                "jumlah": jumlah,
                "harga": harga_beli,
                "subtotal": subtotal_item,
                "satuan": item.get("satuan", "pcs")
            }
            formatted_items.append(formatted_item)
        
        # GANTI: gunakan faktur.html bukan faktur_detail.html
        return render_template("faktur.html", 
                             tipe="pembelian",
                             nomor_faktur=faktur["nomor_faktur"], 
                             tanggal=faktur["tanggal"], 
                             pelanggan=faktur["pelanggan"],
                             telepon=faktur["telepon"],
                             alamat=faktur.get("alamat_pelanggan", ""),
                             kode_supplier=faktur.get("kode_supplier", ""),
                             subtotal=subtotal_to_use,
                             total_diskon=total_diskon,
                             pajak=pajak,
                             total=total_to_use,
                             status_pembayaran=faktur.get("status_pembayaran", "lunas"),
                             metode_pembayaran=faktur.get("metode_pembayaran", "Tunai"),
                             petugas=faktur.get("petugas", ""),
                             items=formatted_items,
                             nama_petugas=session.get('nama_petugas'))
                             
    except Exception as e:
        print(f"Error: {e}")
        import traceback
        traceback.print_exc()
        return f"Error: {e}", 500

# ===============================
# ===== Edit Stok Barang ========
# ===============================
@app.route("/update_stok", methods=["POST"])
@login_required
def update_stok():
    try:
        data = request.get_json(force=True)
        id_detail = int(data["id_detail"])
        harga_beli = float(data["harga_beli"])
        margin = float(data["margin"])
        harga_jual = float(data["harga_jual"])
        stok = int(data["stok"])

        harga_beli = int(round(harga_beli))
        harga_jual = int(round(harga_jual))
        margin = round(margin, 2)

        conn = get_db()
        cur = conn.cursor(dictionary=True)
        cur.execute("""
            UPDATE detail_barang
            SET harga_beli = %s, margin = %s, harga_jual = %s, stok = %s
            WHERE id_detail = %s
        """, (harga_beli, margin, harga_jual, stok, id_detail))

        cur.execute("SELECT id_barang FROM detail_barang WHERE id_detail = %s", (id_detail,))
        row = cur.fetchone()
        if row:
            sinkron_harga_jual(conn, row["id_barang"])

        conn.commit()
        cur.close()
        conn.close()

        return jsonify({"error": False, "message": "Data stok berhasil diperbarui dan harga jual disinkronkan!"})
    except Exception as e:
        tb = traceback.format_exc()
        print(tb)
        return jsonify({"error": True, "message": str(e), "trace": tb}), 500

# ===============================
# ===== Hapus Stok Barang ========  
@app.route("/hapus_stok/<int:id_detail>", methods=["DELETE"])
@login_required
def hapus_stok(id_detail):
    try:
        conn = get_db()
        cur = conn.cursor(dictionary=True)

        cur.execute("SELECT id_barang FROM detail_barang WHERE id_detail = %s", (id_detail,))
        row = cur.fetchone()
        id_barang = row["id_barang"] if row else None

        cur.execute("DELETE FROM detail_barang WHERE id_detail = %s", (id_detail,))
        conn.commit()

        if id_barang:
            sinkron_harga_jual(conn, id_barang)

        cur.close()
        conn.close()
        return jsonify({"error": False, "message": "Data stok berhasil dihapus dan harga jual disinkronkan!"})
    except Exception as e:
        tb = traceback.format_exc()
        print(tb)
        return jsonify({"error": True, "message": str(e), "trace": tb}), 500

# ===============================
# ===== Lihat Stok Barang =======
# ===============================
@app.route("/stok")
@login_required
@role_required('gudang')
def stok():
    try:
        conn = get_db()
        cur = conn.cursor(dictionary=True)
        
        # Query yang sudah dimodifikasi untuk mengambil barcode
        cur.execute("""
        SELECT 
            b.kode_barang,
            b.nama_barang,
            b.barcode,
            SUM(d.stok) AS stok,
            MAX(d.harga_beli) AS harga_beli,
            MAX(d.margin) AS margin,
            MAX(d.harga_jual) AS harga_jual,
            GROUP_CONCAT(d.id_detail) AS id_detail_list
        FROM barang b
        JOIN detail_barang d ON b.id_barang = d.id_barang
        GROUP BY b.kode_barang, b.nama_barang, b.barcode
        ORDER BY b.nama_barang ASC
    """)

        data_stok = cur.fetchall()
        cur.close()
        conn.close()

        # Format data
        for row in data_stok:
            row["harga_beli"] = int(round(float(row["harga_beli"] or 0)))
            row["harga_jual"] = int(round(float(row["harga_jual"] or 0)))
            row["margin"] = round(float(row["margin"] or 0), 2)
            row["stok"] = int(row["stok"] or 0)
            # Pastikan barcode tidak None
            row["barcode"] = row.get("barcode") or ""

        return render_template("stok.html", data_stok=data_stok, datetime=datetime, nama_petugas=session.get('nama_petugas'))
    except Exception as e:
        tb = traceback.format_exc()
        print(tb)
        return jsonify({"error": True, "message": str(e), "trace": tb}), 500

# ===============================
# ===== Penjualan Barang ========
# ===============================
@app.route("/penjualan", methods=["GET", "POST"])
@login_required
@role_required('kasir')
def penjualan():
    if request.method == "POST":
        try:
            data = request.get_json(force=True)
            
            # PERBAIKAN: Tambah parameter uang dibayar dan kembalian
            uang_dibayar = int(data.get("uang_dibayar", 0))
            kembalian = int(data.get("kembalian", 0))
            
            items = data.get("items", [])
            
            # Informasi tambahan dari form pembeli
            no_anggota = data.get("no_anggota", "").strip()
            nama_pembeli_manual = data.get("nama_pembeli_manual", "").strip()
            
            nomor_telepon = data.get("nomor_telepon", "").strip()
            metode_pembayaran = data.get("metode_pembayaran", "Tunai")
            keterangan = data.get("keterangan", "").strip()
            jatuh_tempo = int(data.get("jatuh_tempo", 0) or 0)
            angsuran = int(data.get("angsuran", 0) or 0)
            subtotal = int(data.get("subtotal", 0))
            total_diskon = int(data.get("total_diskon", 0))
            voucher_diskon = int(data.get("voucher_diskon", 0))
            total_bayar = int(data.get("total_bayar", 0))
            total_bayar_awal = int(data.get("total_bayar_awal", total_bayar))
            bunga_persen = float(data.get("bunga_persen", 0) or 0)
            bunga_nominal = int(data.get("bunga_nominal", 0) or 0)
            bunga_amount = int(data.get("bunga_amount", 0) or 0)
            kode_voucher = data.get("kode_voucher", "").strip()
            is_manual_voucher = bool(data.get("is_manual_voucher"))

            vouchers_value = None
            if kode_voucher:
                vouchers_value = kode_voucher
            elif is_manual_voucher and voucher_diskon > 0:
                vouchers_value = f"{voucher_diskon}"

            if not items:
                return jsonify({"error": True, "message": "Tidak ada barang dijual"}), 400

            # PERBAIKAN: Validasi uang dibayar untuk pembayaran tunai
            if metode_pembayaran == "Tunai":
                if uang_dibayar <= 0:
                    return jsonify({"error": True, "message": "Masukkan jumlah uang dibayar"}), 400
                
                if uang_dibayar < total_bayar:
                    return jsonify({"error": True, "message": "Uang dibayar kurang dari total bayar"}), 400
            elif metode_pembayaran == "Kredit":
                if jatuh_tempo <= 0:
                    return jsonify({"error": True, "message": "Jatuh tempo kredit (bulan) wajib diisi"}), 400
                if angsuran <= 0:
                    return jsonify({"error": True, "message": "Angsuran kredit wajib diisi"}), 400
                # Terapkan bunga kredit jika ada
                if bunga_nominal > 0:
                    bunga_amount = bunga_nominal
                elif bunga_persen > 0:
                    bunga_amount = round(total_bayar_awal * (bunga_persen / 100))

                if bunga_amount < 0:
                    bunga_amount = 0

                total_bayar = total_bayar_awal + bunga_amount
                uang_dibayar = 0
                kembalian = 0

                if bunga_amount > 0:
                    bunga_desc = None
                    if bunga_nominal > 0:
                        bunga_desc = f"Bunga kredit: Rp {bunga_amount:,}".replace(',', '.')
                    elif bunga_persen > 0:
                        bunga_desc = f"Bunga kredit: {bunga_persen:.2f}% (Rp {bunga_amount:,})".replace(',', '.')

                    if bunga_desc:
                        keterangan = f"{keterangan} | {bunga_desc}" if keterangan else bunga_desc

                if jatuh_tempo > 0:
                    tempo_desc = f"Jatuh tempo: {jatuh_tempo} bulan"
                    keterangan = f"{keterangan} | {tempo_desc}" if keterangan else tempo_desc

                if angsuran > 0:
                    angsuran_desc = f"Angsuran: Rp {angsuran:,}".replace(',', '.')
                    keterangan = f"{keterangan} | {angsuran_desc}" if keterangan else angsuran_desc

            conn = get_db()
            cur = conn.cursor(dictionary=True)

            # ===== CEK CUSTOMER =====
            id_customer = None
            nama_pembeli_untuk_db = ""  # Untuk disimpan ke database (laporan)
            nama_pembeli_untuk_struk = ""  # Untuk ditampilkan di struk
            nomor_telepon_final = nomor_telepon
            
            if no_anggota:
                cur.execute("""
                    SELECT id_customer, nama_customer, telepon 
                    FROM customer 
                    WHERE no_anggota = %s
                """, (no_anggota,))
                
                existing_customer = cur.fetchone()
                
                if existing_customer:
                    id_customer = existing_customer['id_customer']
                    # Gunakan nama dari database customer untuk member yang valid
                    nama_pembeli_untuk_db = existing_customer['nama_customer']
                    nama_pembeli_untuk_struk = existing_customer['nama_customer']
                    nomor_telepon_final = existing_customer['telepon'] or nomor_telepon
                else:
                    cur.close()
                    conn.close()
                    return jsonify({
                        "error": True, 
                        "message": f"Nomor anggota '{no_anggota}' tidak ditemukan."
                    }), 400
            else:
                # Untuk non-member:
                # - Simpan nama manual ke database (untuk laporan)
                # - Struk tetap kosong (akan tampil PELANGGAN UMUM)
                nama_pembeli_untuk_db = nama_pembeli_manual if nama_pembeli_manual else ""
                nama_pembeli_untuk_struk = ""  # Kosong agar struk tampil "PELANGGAN UMUM"

            # ===== VALIDASI STOK =====
            error_messages = []
            item_details = []  # Simpan detail item untuk faktur
            
            for idx, item in enumerate(items, start=1):
                id_detail = int(item.get("id_detail"))
                jumlah = int(item.get("jumlah", 0))

                cur.execute("""
                    SELECT db.stok, b.nama_barang, b.kode_barang, 
                           b.satuan, db.harga_beli, b.id_kategori
                    FROM detail_barang db
                    JOIN barang b ON db.id_barang = b.id_barang
                    WHERE db.id_detail = %s
                """, (id_detail,))
                
                row = cur.fetchone()
                
                if not row:
                    error_messages.append(f"Item #{idx}: Detail barang tidak ditemukan (ID: {id_detail})")
                    continue
                
                stok_tersedia = int(row["stok"] or 0)
                nama_barang = row["nama_barang"]
                kode_barang = row["kode_barang"]

                if jumlah > stok_tersedia:
                    error_messages.append(
                        f"Item #{idx} ({kode_barang} - {nama_barang}): "
                        f"Stok tidak mencukupi! Tersedia: {stok_tersedia}, Diminta: {jumlah}"
                    )
                elif jumlah <= 0:
                    error_messages.append(
                        f"Item #{idx} ({kode_barang} - {nama_barang}): "
                        f"Jumlah harus lebih dari 0!"
                    )
                else:
                    # Simpan detail item untuk faktur
                    item_details.append({
                        "id_detail": id_detail,
                        "jumlah": jumlah,
                        "harga_jual": int(item.get("harga_jual", 0)),
                        "promo_persen": float(item.get("promo_persen", 0)),
                        "diskon": int(item.get("diskon", 0)),
                        "total": int(item.get("total", 0)),
                        "nama_barang": nama_barang,
                        "kode_barang": kode_barang,
                        "satuan": row["satuan"] or "pcs",
                        "harga_beli": int(row["harga_beli"] or 0),
                        "id_kategori": row["id_kategori"]
                    })

            if error_messages:
                cur.close()
                conn.close()
                return jsonify({
                    "error": True, 
                    "message": "Validasi stok gagal:\n" + "\n".join(error_messages)
                }), 400

            # ===== VALIDASI VOUCHER =====
            id_customer_voucher = None
            if kode_voucher and id_customer:
                cur.execute("""
                    SELECT 
                        cv.id_customer_voucher,
                        cv.id_customer,
                        cv.id_voucher_setting,
                        vs.nama_voucher,
                        vs.minimal_pembelian,
                        vs.nilai_voucher,
                        cv.status
                    FROM customer_vouchers cv
                    JOIN voucher_settings vs ON cv.id_voucher_setting = vs.id_voucher_setting
                    WHERE cv.kode_voucher = %s
                    AND cv.id_customer = %s
                """, (kode_voucher, id_customer))
                
                voucher_data = cur.fetchone()
                
                if not voucher_data:
                    cur.close()
                    conn.close()
                    return jsonify({
                        "error": True, 
                        "message": f"Kode voucher '{kode_voucher}' tidak ditemukan."
                    }), 400
                
                if voucher_data['status'] != 'tersedia':
                    cur.close()
                    conn.close()
                    return jsonify({
                        "error": True, 
                        "message": f"Voucher '{kode_voucher}' sudah tidak dapat digunakan."
                    }), 400
                
                if subtotal < voucher_data['minimal_pembelian']:
                    cur.close()
                    conn.close()
                    return jsonify({
                        "error": True, 
                        "message": f"Subtotal belum mencapai minimal pembelian voucher."
                    }), 400
                
                if voucher_diskon != int(voucher_data['nilai_voucher']):
                    cur.close()
                    conn.close()
                    return jsonify({
                        "error": True, 
                        "message": f"Nilai voucher tidak sesuai."
                    }), 400
                
                id_customer_voucher = voucher_data['id_customer_voucher']

            # ===== PROSES TRANSAKSI =====
            # Generate nomor faktur
            nomor_faktur = generate_nomor_faktur("penjualan")
            
            # PERBAIKAN: Simpan header penjualan dengan data yang benar
            cur.execute("""
                INSERT INTO penjualan 
                (tanggal, id_petugas, no_anggota, nama_pembeli, nomor_telepon, metode_pembayaran, 
                 keterangan, total_harga, faktur, id_customer, uang_dibayar, kembalian, vouchers)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """, (datetime.now(), session.get('user_id'), no_anggota, nama_pembeli_untuk_db, 
                  nomor_telepon_final, metode_pembayaran, keterangan or None, 
                  total_bayar, nomor_faktur, id_customer, uang_dibayar, kembalian, vouchers_value))
            
            id_penjualan = cur.lastrowid

            # ===== SIMPAN DATA KREDIT (JIKA METODE KREDIT) =====
            if metode_pembayaran == "Kredit":
                tanggal_jatuh_tempo = None
                if jatuh_tempo > 0:
                    now = datetime.now()
                    month_index = (now.month - 1) + jatuh_tempo
                    year = now.year + (month_index // 12)
                    month = (month_index % 12) + 1
                    day = min(now.day, calendar.monthrange(year, month)[1])
                    tanggal_jatuh_tempo = datetime(year, month, day).date()

                cur.execute("""
                    INSERT INTO pembayaran_kredit
                    (id_penjualan, lama_angsuran, bunga_kredit, jumlah_angsuran,
                     jumlah_angsuran_dibayar, total_dibayar, jumlah_bayar,
                     sisa_hutang, status_lunas, tanggal_jatuh_tempo,
                     tanggal_bayar, metode_pembayaran, keterangan, id_petugas)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """, (
                    id_penjualan,
                    jatuh_tempo,
                    bunga_amount,
                    angsuran,
                    0,
                    0,
                    0,
                    total_bayar,
                    'belum lunas',
                    tanggal_jatuh_tempo,
                    None,
                    'Kredit',
                    keterangan or None,
                    session.get('user_id')
                ))
            
            # Data untuk struk
            struk_items = []
            # Data untuk faktur
            faktur_items = []
            total_harga_beli = 0
            total_item_global = 0
            
            # Proses setiap item
            for item in item_details:
                id_detail = item["id_detail"]
                jumlah = item["jumlah"]
                harga_jual = item["harga_jual"]
                diskon = item["diskon"]
                total = item["total"]

                # Update total item global
                total_item_global += jumlah

                # Lock row untuk update
                cur.execute("""
                    SELECT db.id_barang, db.stok 
                    FROM detail_barang db
                    WHERE db.id_detail = %s 
                    FOR UPDATE
                """, (id_detail,))
                
                row = cur.fetchone()
                
                if not row:
                    raise ValueError(f"Detail barang ID {id_detail} tidak ditemukan")

                # Update stok
                cur.execute("""
                    UPDATE detail_barang 
                    SET stok = stok - %s 
                    WHERE id_detail = %s
                """, (jumlah, id_detail))

                # Hitung subtotal
                subtotal_item = jumlah * harga_jual
                
                # Hitung total harga beli untuk laba kotor
                total_harga_beli += jumlah * item["harga_beli"]

                # Insert detail penjualan
                cur.execute("""
                    INSERT INTO detail_penjualan 
                    (id_penjualan, id_detail, jumlah, subtotal, diskon, total, faktur, 
                     harga_jual, harga_beli, kode_barang)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """, (id_penjualan, id_detail, jumlah, subtotal_item, diskon, total, 
                      nomor_faktur, harga_jual, item["harga_beli"], item["kode_barang"]))

                # Data untuk struk (format sederhana)
                discount_percent = item["promo_persen"]
                discount_amount = item["diskon"]
                
                struk_items.append({
                    "kode": item["kode_barang"],
                    "nama": item["nama_barang"],
                    "jumlah": jumlah,
                    "harga": harga_jual,
                    "subtotal": total,
                    "discount_percent": discount_percent,
                    "discount_amount": discount_amount
                })
                
                # Data untuk faktur (format lengkap)
                faktur_items.append({
                    "nama_barang": item["nama_barang"],
                    "kode_barang": item["kode_barang"],
                    "jumlah": jumlah,
                    "harga": harga_jual,
                    "subtotal": total,
                    "diskon": item["promo_persen"],
                    "satuan": item["satuan"]
                })

                # Sinkron harga jual
                sinkron_harga_jual(conn, row["id_barang"])

            # ===== UPDATE CUSTOMER & VOUCHER =====
            vouchers_issued = []
            if id_customer:
                # Update total pembelian
                cur.execute("""
                    UPDATE customer 
                    SET total_pembelian = total_pembelian + %s
                    WHERE id_customer = %s
                """, (total_bayar, id_customer))
                
                # Tandai voucher terpakai
                if id_customer_voucher:
                    cur.execute("""
                        UPDATE customer_vouchers 
                        SET status = 'terpakai',
                            tanggal_digunakan = NOW(),
                            id_penjualan_terpakai = %s
                        WHERE id_customer_voucher = %s
                    """, (id_penjualan, id_customer_voucher))
                
                # Cek voucher baru
                cur.execute("""
                    SELECT total_pembelian FROM customer 
                    WHERE id_customer = %s
                """, (id_customer,))
                
                customer = cur.fetchone()
                total_pembelian = float(customer['total_pembelian'] or 0)
                
                # Auto issue voucher
                cur.execute("""
                    SELECT 
                        vs.id_voucher_setting,
                        vs.nama_voucher,
                        vs.minimal_pembelian,
                        vs.nilai_voucher
                    FROM voucher_settings vs
                    WHERE vs.status = 'aktif' 
                    AND vs.minimal_pembelian <= %s
                    AND NOT EXISTS (
                        SELECT 1 FROM customer_vouchers cv
                        WHERE cv.id_customer = %s
                        AND cv.id_voucher_setting = vs.id_voucher_setting
                        AND cv.status = 'tersedia'
                    )
                """, (total_pembelian, id_customer))
                
                eligible_settings = cur.fetchall()
                
                for setting in eligible_settings:
                    cur.execute("""
                        SELECT COUNT(*) as sudah_ada FROM customer_vouchers
                        WHERE id_customer = %s 
                        AND id_voucher_setting = %s
                    """, (id_customer, setting['id_voucher_setting']))
                    
                    sudah_ada = cur.fetchone()['sudah_ada']
                    
                    if sudah_ada == 0:
                        kode_voucher_baru = generate_kode_voucher()
                        
                        cur.execute("""
                            INSERT INTO customer_vouchers 
                            (id_customer, id_voucher_setting, kode_voucher, status, tanggal_diberikan)
                            VALUES (%s, %s, %s, 'tersedia', NOW())
                        """, (id_customer, setting['id_voucher_setting'], kode_voucher_baru))
                        
                        vouchers_issued.append({
                            'kode_voucher': kode_voucher_baru,
                            'nama_voucher': setting['nama_voucher'],
                            'nilai_voucher': int(setting['nilai_voucher']),
                            'minimal_pembelian': int(setting['minimal_pembelian'])
                        })

            # Commit transaksi
            conn.commit()
            
            # ===== GENERATE STRUK DAN FAKTUR =====
            tanggal_str = datetime.now().strftime("%d/%m/%Y %H:%M:%S")
            terbilang = angka_ke_terbilang(total_bayar).capitalize() + " Rupiah"

            # Data pelanggan untuk struk - Gunakan nama_pembeli_untuk_struk (kosong untuk non-member)
            kepada = nama_pembeli_untuk_struk.upper() if nama_pembeli_untuk_struk else "PELANGGAN UMUM"
            up = nomor_telepon_final if nomor_telepon_final else "-"
            if no_anggota:
                up = f"{up} (No. Anggota: {no_anggota})"

            html_struk = render_template("struk_58mm.html",
                                         tipe="penjualan",
                                         nomor_faktur=nomor_faktur,
                                         tanggal=tanggal_str,
                                         kepada=kepada,
                                         nama_pembeli=kepada,  # Kirim juga sebagai nama_pembeli
                                         up=up,
                                         alamat="-",
                                         pengiriman=metode_pembayaran,
                                         nomor_po="-",
                                         mata_uang="IDR",
                                         term="Cash",
                                         dikirim_ke="-",
                                         items=struk_items,
                                         terbilang=terbilang,
                                         penerima="-",
                                         nama_petugas=session.get('nama_petugas'),
                                         total=total_bayar,
                                         total_pajak=0,
                                         biaya_kirim=0,
                                         dibayar=uang_dibayar,
                                         saldo=kembalian,
                                         metode_pembayaran=metode_pembayaran,
                                         total_item_global=total_item_global,
                                         subtotal_sebelum_potongan=subtotal,
                                         total_potongan=(total_diskon + voucher_diskon),
                                         total_diskon_item=total_diskon,
                                         voucher_diskon=voucher_diskon,
                                         voucher_info={
                                             'kode': (kode_voucher if kode_voucher else ('MANUAL' if is_manual_voucher and voucher_diskon > 0 else None)),
                                             'diskon': voucher_diskon
                                         },
                                         interest_percent=bunga_persen if bunga_persen > 0 else None)
            
            # ===== UPDATE HTML CONTENT DI TABEL FAKTUR_PENJUALAN =====
            # Hitung laba kotor
            laba_kotor = total_bayar - total_harga_beli
            
            # Data pelanggan untuk faktur - Gunakan nama dari database
            pelanggan_nama = nama_pembeli_untuk_db if nama_pembeli_untuk_db else "Customer Umum"
            if no_anggota:
                pelanggan_nama = f"{pelanggan_nama} (Anggota: {no_anggota})"
            
            # Generate HTML faktur lengkap
            html_faktur = render_template("faktur.html",
                                         tipe="penjualan",
                                         nomor_faktur=nomor_faktur,
                                         tanggal=tanggal_str,
                                         pelanggan=pelanggan_nama,
                                         telepon=nomor_telepon_final or "-",
                                         alamat="-",
                                         metode_pembayaran=metode_pembayaran,
                                         nama_petugas=session.get('nama_petugas'),
                                         status_pembayaran="lunas",
                                         items=faktur_items,
                                         subtotal=subtotal,
                                         total_diskon=total_diskon + voucher_diskon,
                                         pajak=0,
                                         total_harga_beli=total_harga_beli,
                                         profit=laba_kotor,
                                         total=total_bayar,
                                         uang_dibayar=uang_dibayar,
                                         kembalian=kembalian,
                                         no_anggota=no_anggota)
            
            # Update html_content di tabel faktur_penjualan
            try:
                cur.execute("""
                    UPDATE faktur_penjualan 
                    SET html_content = %s,
                        dicetak_pada = NOW()
                    WHERE faktur = %s
                """, (html_faktur, nomor_faktur))
                conn.commit()
            except Exception as e:
                print(f"Warning: Gagal update html_content: {e}")
            
            cur.close()
            conn.close()
            
            # ===== RESPONSE YANG BENAR =====
            response_data = {
                "error": False, 
                "message": "✅ Transaksi penjualan berhasil disimpan!", 
                "id_penjualan": id_penjualan, 
                "nomor_faktur": nomor_faktur,
                "struk_html": html_struk,
                "faktur_url": url_for('lihat_faktur_penjualan', faktur=nomor_faktur),
                "print_struk_url": url_for('cetak_struk', faktur=nomor_faktur),
                "auto_print": True,
                "total_item_global": total_item_global,
                "total_bayar": total_bayar,
                "uang_dibayar": uang_dibayar,
                "kembalian": kembalian
            }
            
            # Tambahkan informasi voucher
            if vouchers_issued:
                voucher_messages = []
                for voucher in vouchers_issued:
                    voucher_messages.append(
                        f"🎉 {voucher['kode_voucher']}: {voucher['nama_voucher']} "
                        f"(Rp {voucher['nilai_voucher']:,})"
                    )
                
                response_data["vouchers_issued"] = vouchers_issued
                response_data["voucher_message"] = "\n".join(voucher_messages)
                response_data["message"] += f"\n\nCustomer mendapatkan {len(vouchers_issued)} voucher baru!"
            
            if kode_voucher:
                response_data["message"] += f"\n\n✅ Voucher {kode_voucher} berhasil digunakan!"
            
            return jsonify(response_data)

        except ValueError as ve:
            # Error validasi bisnis
            return jsonify({"error": True, "message": str(ve)}), 400
            
        except Exception as e:
            tb = traceback.format_exc()
            print("ERROR PENJUALAN:")
            print(tb)
            return jsonify({
                "error": True, 
                "message": f"Terjadi kesalahan: {str(e)}", 
                "trace": tb
            }), 500

    return render_template("penjualan.html", datetime=datetime, nama_petugas=session.get('nama_petugas'))
    
# ===============================
# ===== API Endpoints ===========
# ===============================

@app.route("/api/search-products")
@login_required
def search_products():
    query = request.args.get('q', '').strip()
    
    if not query:
        return jsonify([])
    
    conn = get_db()
    cur = conn.cursor(dictionary=True)
    
    cur.execute("""
        SELECT 
            db.id_detail,
            b.kode_barang,
            b.nama_barang,
            db.harga_jual,
            db.stok,
            b.satuan
        FROM detail_barang db
        JOIN barang b ON db.id_barang = b.id_barang
        WHERE (b.kode_barang LIKE %s OR b.nama_barang LIKE %s OR b.barcode LIKE %s)
        AND db.stok > 0
        AND db.id_detail = (
            SELECT d2.id_detail
            FROM detail_barang d2
            WHERE d2.id_barang = db.id_barang AND d2.stok > 0
            ORDER BY d2.harga_jual DESC, d2.stok DESC, d2.dibuat_pada DESC
            LIMIT 1
        )
        ORDER BY b.nama_barang
        LIMIT 10
    """, (f"%{query}%", f"%{query}%", f"%{query}%"))
    
    products = cur.fetchall()
    cur.close()
    conn.close()
    
    return jsonify(products)

@app.route("/api/get-product/<int:id_detail>")
@login_required
def get_product(id_detail):
    conn = get_db()
    cur = conn.cursor(dictionary=True)
    
    cur.execute("""
        SELECT 
            db.id_detail,
            b.kode_barang,
            b.nama_barang,
            db.harga_jual,
            db.stok,
            b.satuan,
            db.harga_beli,
            b.id_kategori
        FROM detail_barang db
        JOIN barang b ON db.id_barang = b.id_barang
        WHERE db.id_detail = %s
    """, (id_detail,))
    
    product = cur.fetchone()
    cur.close()
    conn.close()
    
    if not product:
        return jsonify({"error": True, "message": "Produk tidak ditemukan"}), 404
    
    return jsonify(product)

@app.route("/api/check-member")
@login_required
def check_member():
    query = request.args.get('q', '').strip()
    
    conn = get_db()
    cur = conn.cursor(dictionary=True)
    
    if not query:
        # Tampilkan semua member jika tidak ada query
        cur.execute("""
            SELECT 
                id_customer,
                no_anggota,
                nama_customer,
                telepon,
                total_pembelian
            FROM customer 
            ORDER BY no_anggota ASC
            LIMIT 100
        """)
        customers = cur.fetchall()
        cur.close()
        conn.close()
        return jsonify(customers)
    else:
        # Cari member berdasarkan query
        cur.execute("""
            SELECT 
                id_customer,
                no_anggota,
                nama_customer,
                telepon,
                total_pembelian
            FROM customer 
            WHERE no_anggota LIKE %s OR nama_customer LIKE %s OR telepon LIKE %s
            ORDER BY no_anggota ASC
            LIMIT 50
        """, (f"%{query}%", f"%{query}%", f"%{query}%"))
        customers = cur.fetchall()
        cur.close()
        conn.close()
        return jsonify(customers)


@app.route('/struk/view/<int:id_faktur>')
@login_required
def view_struk(id_faktur):
    """Route untuk melihat struk berdasarkan id_faktur"""
    conn = get_db()
    cur = conn.cursor(dictionary=True)
    
    # Cari faktur berdasarkan id_faktur
    cur.execute("""
        SELECT fp.*, p.*, pt.nama_petugas 
        FROM faktur_penjualan fp
        JOIN penjualan p ON fp.id_penjualan = p.id_penjualan
        LEFT JOIN petugas pt ON p.id_petugas = pt.id_petugas
        WHERE fp.id_faktur_penjualan = %s
    """, (id_faktur,))
    
    faktur_data = cur.fetchone()
    
    if not faktur_data:
        return "Faktur tidak ditemukan", 404
    
    # PERBAIKAN: Ambil data pelanggan dengan cara yang benar
    no_anggota = faktur_data.get("no_anggota", "")
    nama_pembeli = faktur_data.get("nama_pembeli", "")
    
    # Jika ada no_anggota, ambil nama dari tabel customer
    if no_anggota:
        cur.execute("""
            SELECT nama_customer, telepon 
            FROM customer 
            WHERE no_anggota = %s
        """, (no_anggota,))
        
        customer_data = cur.fetchone()
        if customer_data:
            nama_pembeli = customer_data['nama_customer']
            no_telepon = customer_data['telepon'] or "-"
        else:
            # Fallback ke nama di tabel penjualan
            no_telepon = faktur_data.get("nomor_telepon") or "-"
    else:
        # Untuk non-member, gunakan nama dari tabel penjualan
        nama_pembeli = nama_pembeli or "PELANGGAN UMUM"
        no_telepon = faktur_data.get("nomor_telepon") or "-"
    
    # Ambil detail penjualan
    cur.execute("""
        SELECT dp.*, b.nama_barang, b.kode_barang
        FROM detail_penjualan dp
        JOIN detail_barang db ON dp.id_detail = db.id_detail
        JOIN barang b ON db.id_barang = b.id_barang
        WHERE dp.id_penjualan = %s
    """, (faktur_data['id_penjualan'],))
    
    items = cur.fetchall()
    
    # Format items untuk struk
    struk_items = []
    total_item_global = 0
    
    for item in items:
        jumlah_item = item["jumlah"]
        total_item_global += jumlah_item
        
        struk_items.append({
            "kode": item["kode_barang"],
            "nama": item["nama_barang"],
            "jumlah": jumlah_item,
            "harga": int(item["harga_jual"] or 0),
            "subtotal": int(item["total"] or 0)
        })
    
    # Tentukan nama yang akan ditampilkan
    nama_tampil = nama_pembeli.upper() if nama_pembeli else "PELANGGAN UMUM"
    
    # Info kontak/UP
    up = no_telepon or "-"
    if no_anggota:
        up = f"{up} (No. Anggota: {no_anggota})"
    
    tanggal_str = faktur_data["tanggal_faktur"].strftime("%d/%m/%Y %H:%M:%S")
    terbilang = angka_ke_terbilang(faktur_data["grand_total"]).capitalize() + " Rupiah"

    subtotal_sebelum_potongan = int(faktur_data.get("subtotal") or 0)
    diskon_item = int(faktur_data.get("total_diskon") or 0)
    total_setelah_diskon_item = max(0, subtotal_sebelum_potongan - diskon_item)
    total_final = int(faktur_data.get("grand_total") or 0)
    voucher_infer = max(0, total_setelah_diskon_item - total_final)
    total_potongan = diskon_item + voucher_infer
    
    # PERBAIKAN: Ambil uang dibayar dan kembalian
    uang_dibayar = int(faktur_data.get("uang_dibayar") or 0)
    kembalian = int(faktur_data.get("kembalian") or 0)
    
    html_struk = render_template("struk_58mm.html",
                                 tipe="penjualan",
                                 nomor_faktur=faktur_data["faktur"],
                                 tanggal=tanggal_str,
                                 kepada=nama_tampil,
                                 nama_pembeli=nama_tampil,
                                 up=up,
                                 alamat="-",
                                 pengiriman=faktur_data["metode_pembayaran"],
                                 nomor_po="-",
                                 mata_uang="IDR",
                                 term="Cash",
                                 dikirim_ke="-",
                                 items=struk_items,
                                 terbilang=terbilang,
                                 penerima="-",
                                 nama_petugas=faktur_data["nama_petugas"],
                                 total=float(faktur_data["grand_total"] or 0),
                                 total_pajak=0,
                                 biaya_kirim=0,
                                 dibayar=uang_dibayar,
                                 saldo=kembalian,
                                 metode_pembayaran=faktur_data["metode_pembayaran"],
                                 total_item_global=total_item_global,
                                 subtotal_sebelum_potongan=subtotal_sebelum_potongan,
                                 total_potongan=total_potongan,
                                 total_diskon_item=diskon_item,
                                 voucher_diskon=voucher_infer,
                                 voucher_info=None,
                                 interest_percent=None,
                                 debug_mode=request.args.get('debug') == 'true')
    
    cur.close()
    conn.close()
    
    # Cek parameter auto_print
    auto_print = request.args.get('auto_print', '0') == '1'
    
    if auto_print:
        # Return dengan JavaScript untuk auto print
        return f"""
        <!DOCTYPE html>
        <html>
        <head>
            <title>Cetak Struk - {faktur_data['faktur']}</title>
            <script>
                window.onload = function() {{
                    window.print();
                    setTimeout(function() {{
                        window.close();
                    }}, 1000);
                }};
            </script>
        </head>
        <body>
            {html_struk}
        </body>
        </html>
        """
    else:
        return html_struk


@app.route('/cetak-struk/<faktur>')
@login_required
def cetak_struk(faktur):
    """Route khusus untuk mencetak struk"""
    conn = get_db()
    cur = conn.cursor(dictionary=True)
    
    # Ambil data penjualan
    cur.execute("""
        SELECT p.*, pt.nama_petugas 
        FROM penjualan p
        LEFT JOIN petugas pt ON p.id_petugas = pt.id_petugas
        WHERE p.faktur = %s
    """, (faktur,))
    
    penjualan_data = cur.fetchone()
    
    if not penjualan_data:
        return "Faktur tidak ditemukan", 404
    
    # PERBAIKAN: Ambil data pelanggan dengan cara yang benar
    no_anggota = penjualan_data.get("no_anggota", "")
    nama_pembeli_db = penjualan_data.get("nama_pembeli", "")
    
    # Jika ada no_anggota, ambil nama dari tabel customer (untuk member)
    if no_anggota and no_anggota not in ['', '0000']:
        cur.execute("""
            SELECT nama_customer, telepon 
            FROM customer 
            WHERE no_anggota = %s
        """, (no_anggota,))
        
        customer_data = cur.fetchone()
        if customer_data:
            nama_pembeli_untuk_struk = customer_data['nama_customer']
            no_telepon = customer_data['telepon'] or "-"
        else:
            # Fallback
            nama_pembeli_untuk_struk = nama_pembeli_db or "PELANGGAN UMUM"
            no_telepon = penjualan_data.get("nomor_telepon") or "-"
    else:
        # Untuk non-member, SELALU tampilkan "PELANGGAN UMUM" di struk
        # (nama_pembeli_db disimpan untuk laporan saja)
        nama_pembeli_untuk_struk = "PELANGGAN UMUM"
        no_telepon = penjualan_data.get("nomor_telepon") or "-"
    
    # Ambil detail penjualan
    cur.execute("""
        SELECT dp.*, b.nama_barang, b.kode_barang
        FROM detail_penjualan dp
        JOIN detail_barang db ON dp.id_detail = db.id_detail
        JOIN barang b ON db.id_barang = b.id_barang
        WHERE dp.faktur = %s
    """, (faktur,))
    
    items = cur.fetchall()
    
    # Format items untuk struk
    struk_items = []
    total_item_global = 0
    
    for item in items:
        jumlah_item = item["jumlah"]
        total_item_global += jumlah_item
        
        struk_items.append({
            "kode": item["kode_barang"],
            "nama": item["nama_barang"],
            "jumlah": jumlah_item,
            "harga": int(item["harga_jual"] or 0),
            "subtotal": int(item["total"] or 0)
        })
    
    # Tentukan nama yang akan ditampilkan di struk
    nama_tampil = nama_pembeli_untuk_struk.upper() if nama_pembeli_untuk_struk else "PELANGGAN UMUM"
    
    # Info kontak/UP
    up = no_telepon or "-"
    if no_anggota and no_anggota not in ['', '0000']:
        up = f"{up} (No. Anggota: {no_anggota})"
    
    tanggal_str = penjualan_data["tanggal"].strftime("%d/%m/%Y %H:%M:%S")
    terbilang = angka_ke_terbilang(penjualan_data["total_harga"]).capitalize() + " Rupiah"
    
    # PERBAIKAN: Hitung uang dibayar dan kembalian dari database
    uang_dibayar = int(penjualan_data.get("uang_dibayar") or 0)
    kembalian = int(penjualan_data.get("kembalian") or 0)
    
    html_struk = render_template("struk_58mm.html",
                                 tipe="penjualan",
                                 nomor_faktur=faktur,
                                 tanggal=tanggal_str,
                                 kepada=nama_tampil,
                                 nama_pembeli=nama_tampil,
                                 up=up,
                                 alamat="-",
                                 pengiriman=penjualan_data["metode_pembayaran"],
                                 nomor_po="-",
                                 mata_uang="IDR",
                                 term="Cash",
                                 dikirim_ke="-",
                                 items=struk_items,
                                 terbilang=terbilang,
                                 penerima="-",
                                 nama_petugas=penjualan_data["nama_petugas"],
                                 total=float(penjualan_data["total_harga"] or 0),
                                 total_pajak=0,
                                 biaya_kirim=0,
                                 dibayar=uang_dibayar,
                                 saldo=kembalian,
                                 metode_pembayaran=penjualan_data["metode_pembayaran"],
                                 total_item_global=total_item_global,
                                 voucher_info=None,
                                 interest_percent=None,
                                 debug_mode=request.args.get('debug') == 'true')
    
    cur.close()
    conn.close()
    
    # Cek parameter auto_print
    auto_print = request.args.get('auto_print', '0') == '1'
    
    if auto_print:
        # Return dengan JavaScript untuk auto print
        return f"""
        <!DOCTYPE html>
        <html>
        <head>
            <title>Cetak Struk - {faktur}</title>
            <script>
                window.onload = function() {{
                    window.print();
                    setTimeout(function() {{
                        window.close();
                    }}, 1000);
                }};
            </script>
        </head>
        <body>
            {html_struk}
        </body>
        </html>
        """
    else:
        return html_struk


def has_endpoint(endpoint):
    """Cek apakah endpoint ada di aplikasi"""
    from flask import current_app
    try:
        return endpoint in current_app.view_functions
    except:
        return False

# ===== API ENDPOINT UNTUK CEK CUSTOMER DAN VOUCHER =====
@app.route("/api/check-customer-by-noanggota/<no_anggota>", methods=["GET"])
@login_required
def check_customer_by_noanggota(no_anggota):
    """Cek customer berdasarkan nomor anggota dan ambil voucher yang tersedia"""
    try:
        conn = get_db()
        cur = conn.cursor(dictionary=True)
        
        # Cek customer
        cur.execute("""
            SELECT 
                id_customer,
                no_anggota,
                nama_customer,
                telepon,
                email,
                alamat,
                tipe,
                total_pembelian
            FROM customer
            WHERE no_anggota = %s
            AND status = 'aktif'
        """, (no_anggota,))
        
        customer = cur.fetchone()
        
        if not customer:
            cur.close()
            conn.close()
            return jsonify({
                "error": False,
                "has_customer": False,
                "message": "Nomor anggota tidak ditemukan"
            })
        
        # Ambil voucher yang tersedia untuk customer ini
        cur.execute("""
            SELECT 
                cv.id_customer_voucher,
                cv.kode_voucher,
                cv.status,
                cv.tanggal_diberikan,
                vs.nama_voucher,
                vs.minimal_pembelian,
                vs.nilai_voucher,
                vs.keterangan
            FROM customer_vouchers cv
            JOIN voucher_settings vs ON cv.id_voucher_setting = vs.id_voucher_setting
            WHERE cv.id_customer = %s
            AND cv.status = 'tersedia'
            AND vs.status = 'aktif'
            ORDER BY vs.minimal_pembelian ASC, cv.tanggal_diberikan DESC
        """, (customer['id_customer'],))
        
        vouchers = cur.fetchall()
        
        cur.close()
        conn.close()
        
        return jsonify({
            "error": False,
            "has_customer": True,
            "customer": {
                "id_customer": customer['id_customer'],
                "no_anggota": customer['no_anggota'],
                "nama_customer": customer['nama_customer'],
                "telepon": customer['telepon'],
                "email": customer['email'],
                "alamat": customer['alamat'],
                "tipe": customer['tipe'],
                "total_pembelian": float(customer['total_pembelian'] or 0)
            },
            "vouchers": vouchers,
            "message": f"Customer ditemukan dengan {len(vouchers)} voucher tersedia"
        })
        
    except Exception as e:
        print(f"Error checking customer: {str(e)}")
        return jsonify({
            "error": True,
            "message": f"Terjadi kesalahan: {str(e)}"
        }), 500


@app.route("/api/validate-voucher", methods=["POST"])
@login_required
def validate_voucher():
    """Validasi kode voucher"""
    try:
        data = request.get_json()
        kode_voucher = data.get("kode_voucher", "").strip()
        id_customer = data.get("id_customer")
        subtotal = float(data.get("subtotal", 0))
        
        if not kode_voucher:
            return jsonify({
                "error": True,
                "message": "Kode voucher tidak boleh kosong"
            }), 400
        
        if not id_customer:
            return jsonify({
                "error": True,
                "message": "Customer belum dipilih"
            }), 400
        
        conn = get_db()
        cur = conn.cursor(dictionary=True)
        
        # Validasi voucher
        cur.execute("""
            SELECT 
                cv.id_customer_voucher,
                cv.kode_voucher,
                cv.status,
                cv.id_customer,
                vs.nama_voucher,
                vs.minimal_pembelian,
                vs.nilai_voucher,
                vs.keterangan
            FROM customer_vouchers cv
            JOIN voucher_settings vs ON cv.id_voucher_setting = vs.id_voucher_setting
            WHERE cv.kode_voucher = %s
            AND cv.id_customer = %s
        """, (kode_voucher, id_customer))
        
        voucher = cur.fetchone()
        
        cur.close()
        conn.close()
        
        if not voucher:
            return jsonify({
                "error": True,
                "valid": False,
                "message": "Kode voucher tidak ditemukan atau tidak valid untuk customer ini"
            }), 400
        
        if voucher['status'] != 'tersedia':
            return jsonify({
                "error": True,
                "valid": False,
                "message": f"Voucher sudah tidak dapat digunakan (Status: {voucher['status']})"
            }), 400
        
        # Cek minimal pembelian
        if subtotal < voucher['minimal_pembelian']:
            return jsonify({
                "error": True,
                "valid": False,
                "message": f"Subtotal pembelian belum mencapai minimal pembelian voucher (Rp {int(voucher['minimal_pembelian']):,})",
                "minimal_pembelian": float(voucher['minimal_pembelian']),
                "nilai_voucher": float(voucher['nilai_voucher'])
            }), 400
        
        return jsonify({
            "error": False,
            "valid": True,
            "voucher": {
                "id_customer_voucher": voucher['id_customer_voucher'],
                "kode_voucher": voucher['kode_voucher'],
                "nama_voucher": voucher['nama_voucher'],
                "nilai_voucher": float(voucher['nilai_voucher']),
                "minimal_pembelian": float(voucher['minimal_pembelian']),
                "keterangan": voucher['keterangan']
            },
            "message": "Voucher valid dan dapat digunakan"
        })
        
    except Exception as e:
        print(f"Error validating voucher: {str(e)}")
        return jsonify({
            "error": True,
            "message": f"Terjadi kesalahan: {str(e)}"
        }), 500
# ===============================
# ===== Hapus Faktur ============
# ===============================
@app.route("/faktur/delete/<int:id_faktur>", methods=["DELETE"])
@login_required
def hapus_faktur(id_faktur):
    try:
        conn = get_db_faktur()
        cur = conn.cursor(dictionary=True)

        # Pastikan faktur ada
        cur.execute("SELECT * FROM faktur_master WHERE id_faktur = %s", (id_faktur,))
        faktur = cur.fetchone()

        if not faktur:
            cur.close()
            conn.close()
            return jsonify({"error": True, "message": "Faktur tidak ditemukan"}), 404

        # Hapus faktur
        cur.execute("DELETE FROM faktur_master WHERE id_faktur = %s", (id_faktur,))
        conn.commit()

        cur.close()
        conn.close()
        return jsonify({"error": False, "message": f"Faktur {faktur['nomor_faktur']} berhasil dihapus!"})

    except Exception as e:
        tb = traceback.format_exc()
        print(tb)
        return jsonify({"error": True, "message": str(e), "trace": tb}), 500
    
# ===============================
# ===== API List Barang =========
# ===============================
@app.route("/api/list_barang")
@login_required
def list_barang():
    try:
        conn = get_db()
        cur = conn.cursor(dictionary=True)
        
        # QUERY YANG BENAR - INCLUDE BARCODE
        cur.execute("""
            SELECT 
                b.id_barang,
                b.kode_barang,
                b.nama_barang,
                b.barcode,
                COALESCE(MAX(d.harga_jual), 0) as harga_jual_tertinggi,
                COALESCE(SUM(d.stok), 0) as total_stok
            FROM barang b
            LEFT JOIN detail_barang d ON b.id_barang = d.id_barang
            GROUP BY b.id_barang, b.kode_barang, b.nama_barang, b.barcode
            ORDER BY b.nama_barang ASC
        """)
        barang = cur.fetchall()
        cur.close()
        conn.close()
        
        # Convert data
        for item in barang:
            item['harga_jual_tertinggi'] = int(item['harga_jual_tertinggi'] or 0)
            item['total_stok'] = int(item['total_stok'] or 0)
            
            # PENTING: Convert barcode ke string atau None
            if item['barcode']:
                item['barcode'] = str(item['barcode'])
            else:
                item['barcode'] = None
        
        return jsonify({"error": False, "barang": barang})
        
    except Exception as e:
        tb = traceback.format_exc()
        print("ERROR di list_barang:")
        print(tb)
        return jsonify({"error": True, "message": str(e)}), 500


# ===============================
# ===== Halaman Master Data =====
# ===============================
@app.route("/master-data")
@login_required
def master_data():
    return render_template("master_data.html", nama_petugas=session.get('nama_petugas'))

# ===== ROUTE MASTER DATA DETAIL =====
@app.route("/master/supplier")
@login_required
def master_supplier():
    return render_template("master_supplier.html", nama_petugas=session.get('nama_petugas'))

@app.route("/master/customer")
@login_required
def master_customer():
    return render_template("master_customer.html", nama_petugas=session.get('nama_petugas'))

@app.route("/master/kategori")
@login_required
def master_kategori():
    return render_template("master_kategori.html", nama_petugas=session.get('nama_petugas'))

@app.route("/master/petugas")
@login_required
def master_petugas():
    return render_template("master_petugas.html", nama_petugas=session.get('nama_petugas'))

@app.route("/master/barang")
@login_required
def master_barang():
    return render_template("data_barang.html", nama_petugas=session.get('nama_petugas'))

@app.route("/master/vouchers")
@login_required
def master_vouchers():
    return render_template("master_vouchers.html", nama_petugas=session.get('nama_petugas'))

# ===============================
# ===== Laporan Laba Rugi =======
# ===============================
@app.route("/laporan")
@login_required
def laporan():
    return render_template("laporan_laba_rugi.html", nama_petugas=session.get('nama_petugas'))

# ===============================
# ===== API Laba Rugi Detail ====
# ===== (FIFO Method - Akurat) ==
# ===============================
@app.route("/api/laba_rugi")
@login_required
def api_laba_rugi():
    try:
        # Ambil parameter dari request
        periode = request.args.get('periode', 'bulan')
        tanggal_mulai = request.args.get('tanggal_mulai', '')
        tanggal_selesai = request.args.get('tanggal_selesai', '')
        
        conn = get_db()
        cur = conn.cursor(dictionary=True)
        now = datetime.now()

        # Tentukan filter tanggal berdasarkan periode atau tanggal kustom
        if tanggal_mulai and tanggal_selesai:
            # Jika ada tanggal kustom, gunakan itu
            where_clause = "WHERE DATE(p.tanggal) BETWEEN %s AND %s"
            params = (tanggal_mulai, tanggal_selesai)
            
            # Format periode text
            try:
                tgl_mulai = datetime.strptime(tanggal_mulai, '%Y-%m-%d')
                tgl_selesai = datetime.strptime(tanggal_selesai, '%Y-%m-%d')
                periode_text = f"{tgl_mulai.strftime('%d %B %Y')} - {tgl_selesai.strftime('%d %B %Y')}"
            except:
                periode_text = f"{tanggal_mulai} - {tanggal_selesai}"
                
        elif periode == 'hari':
            tanggal_filter = now.date()
            where_clause = "WHERE DATE(p.tanggal) = %s"
            params = (tanggal_filter,)
            periode_text = now.strftime('%d %B %Y')
            
        elif periode == 'bulan':
            tanggal_filter = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
            where_clause = "WHERE p.tanggal >= %s"
            params = (tanggal_filter,)
            periode_text = now.strftime('%B %Y')
            
        elif periode == 'tahun':
            tanggal_filter = now.replace(month=1, day=1, hour=0, minute=0, second=0, microsecond=0)
            where_clause = "WHERE p.tanggal >= %s"
            params = (tanggal_filter,)
            periode_text = now.strftime('Tahun %Y')
            
        elif periode == 'semua':
            where_clause = ""
            params = ()
            periode_text = "Semua Periode"
            
        else:
            # Default ke bulan ini jika periode tidak dikenali
            tanggal_filter = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
            where_clause = "WHERE p.tanggal >= %s"
            params = (tanggal_filter,)
            periode_text = now.strftime('%B %Y')

        # Query yang lebih akurat dengan detail per barang dari detail_penjualan
        query = f"""
            SELECT 
                dp.kode_barang,
                b.nama_barang,
                b.satuan,
                SUM(dp.jumlah) as jumlah_terjual,
                AVG(dp.harga_jual) as harga_jual_rata,
                MAX(dp.harga_jual) as harga_jual_tertinggi,
                MIN(dp.harga_jual) as harga_jual_terendah,
                SUM(dp.harga_beli * dp.jumlah) as total_hpp,
                SUM(dp.diskon) as total_diskon,
                SUM(dp.total) as total_pendapatan
            FROM detail_penjualan dp
            JOIN penjualan p ON dp.id_penjualan = p.id_penjualan
            LEFT JOIN barang b ON dp.kode_barang = b.kode_barang
            {where_clause}
            GROUP BY dp.kode_barang, b.nama_barang, b.satuan
            HAVING jumlah_terjual > 0
            ORDER BY b.nama_barang ASC
        """
        
        cur.execute(query, params)
        rows = cur.fetchall()

        detail = []
        total_summary = {
            'total_hpp': 0,
            'total_pendapatan': 0,
            'total_diskon': 0,
            'total_laba_kotor': 0,
            'total_laba_bersih': 0
        }

        for r in rows:
            kode_barang = r['kode_barang']
            nama_barang = r['nama_barang'] or kode_barang
            satuan = r['satuan'] or 'pcs'
            jumlah_terjual = int(r['jumlah_terjual'] or 0)
            harga_jual_rata = int(r['harga_jual_rata'] or 0)
            harga_jual_tertinggi = int(r['harga_jual_tertinggi'] or 0)
            harga_jual_terendah = int(r['harga_jual_terendah'] or 0)
            total_hpp = int(r['total_hpp'] or 0)
            total_diskon = int(r['total_diskon'] or 0)
            total_pendapatan = int(r['total_pendapatan'] or 0)
            
            # Perhitungan laba
            # Catatan: dp.total sudah bersih setelah diskon item
            laba_kotor = total_pendapatan - total_hpp
            laba_bersih = laba_kotor
            persentase_laba = (laba_bersih / total_pendapatan * 100) if total_pendapatan > 0 else 0

            detail.append({
                "kode_barang": kode_barang,
                "nama_barang": nama_barang,
                "satuan": satuan,
                "jumlah_terjual": jumlah_terjual,
                "harga_jual_rata": harga_jual_rata,
                "harga_jual_tertinggi": harga_jual_tertinggi,
                "harga_jual_terendah": harga_jual_terendah,
                "total_hpp": total_hpp,
                "total_pendapatan": total_pendapatan,
                "total_diskon": total_diskon,
                "laba_kotor": laba_kotor,
                "laba_bersih": laba_bersih,
                "persentase_laba": round(persentase_laba, 2)
            })

            # Akumulasi total
            total_summary['total_hpp'] += total_hpp
            total_summary['total_pendapatan'] += total_pendapatan
            total_summary['total_diskon'] += total_diskon
            total_summary['total_laba_kotor'] += laba_kotor
            total_summary['total_laba_bersih'] += laba_bersih

        # Hitung persentase total
        total_summary['persentase_laba_total'] = (
            (total_summary['total_laba_bersih'] / total_summary['total_pendapatan'] * 100)
            if total_summary['total_pendapatan'] > 0 else 0
        )

        cur.close()
        conn.close()

        return jsonify({
            "error": False,
            "periode": periode,
            "periode_text": periode_text,
            "summary": total_summary,
            "detail": detail,
            "jumlah_barang": len(detail)
        })

    except Exception as e:
        tb = traceback.format_exc()
        print("❌ ERROR API LABA RUGI:")
        print(tb)
        return jsonify({"error": True, "message": str(e), "trace": tb}), 500
        
# ===============================
# ===== HALAMAN LAPORAN LABA RUGI A4 ====
# ===============================
@app.route("/laporan/laba-rugi-a4")
@login_required
def laporan_laba_rugi_a4():
    """Halaman laporan laba rugi format A4"""
    # Ambil parameter dari URL
    periode = request.args.get('periode', 'bulan')
    cetak = request.args.get('cetak', '0')
    
    return render_template(
        'laporan_laba_rugi_a4.html',
        nama_petugas=session.get('nama_petugas'),
        periode=periode,
        cetak=cetak
    )

# ===============================
# ===== API LAPORAN LABA RUGI A4 DATA ====
# ===============================
@app.route("/api/laporan/laba-rugi-a4/data")
@login_required
def laporan_laba_rugi_a4_data():
    """API untuk data laporan laba rugi A4"""
    try:
        periode = request.args.get('periode', 'bulan')
        tanggal_mulai = request.args.get('tanggal_mulai')
        tanggal_selesai = request.args.get('tanggal_selesai')
        
        conn = get_db()
        cur = conn.cursor(dictionary=True)
        
        # Build WHERE clause based on parameters
        where_clause = "WHERE 1=1"
        params = []
        
        if tanggal_mulai and tanggal_selesai:
            where_clause += " AND DATE(p.tanggal) BETWEEN %s AND %s"
            params.extend([tanggal_mulai, tanggal_selesai])
            periode_text = f"{tanggal_mulai} s/d {tanggal_selesai}"
        elif periode == 'hari':
            tanggal_hari = datetime.now().date()
            where_clause += " AND DATE(p.tanggal) = %s"
            params.append(tanggal_hari)
            periode_text = datetime.now().strftime('%d %B %Y')
        elif periode == 'bulan':
            tanggal_awal_bulan = datetime.now().replace(day=1).date()
            where_clause += " AND DATE(p.tanggal) >= %s"
            params.append(tanggal_awal_bulan)
            periode_text = datetime.now().strftime('%B %Y')
        elif periode == 'tahun':
            tanggal_awal_tahun = datetime.now().replace(month=1, day=1).date()
            where_clause += " AND DATE(p.tanggal) >= %s"
            params.append(tanggal_awal_tahun)
            periode_text = datetime.now().strftime('Tahun %Y')
        else:
            periode_text = "Semua Periode"
        
        # Query untuk mendapatkan detail laba rugi per barang
        query = f"""
            SELECT 
                dp.kode_barang,
                b.nama_barang,
                b.satuan,
                SUM(dp.jumlah) as jumlah_terjual,
                AVG(dp.harga_jual) as rata_harga_jual,
                MAX(dp.harga_jual) as harga_jual_tertinggi,
                MIN(dp.harga_jual) as harga_jual_terendah,
                SUM(dp.harga_beli * dp.jumlah) as total_hpp,
                SUM(dp.diskon) as total_diskon,
                SUM(dp.total) as total_pendapatan
            FROM detail_penjualan dp
            JOIN penjualan p ON dp.id_penjualan = p.id_penjualan
            LEFT JOIN barang b ON dp.kode_barang = b.kode_barang
            {where_clause}
            GROUP BY dp.kode_barang, b.nama_barang, b.satuan
            HAVING jumlah_terjual > 0
            ORDER BY b.nama_barang ASC
        """
        
        cur.execute(query, params)
        rows = cur.fetchall()
        
        # Hitung total-total
        detail_laporan = []
        total_keseluruhan = {
            'jumlah_terjual': 0,
            'total_hpp': 0,
            'total_pendapatan': 0,
            'total_laba_kotor': 0,
            'total_diskon': 0,
            'total_laba_bersih': 0
        }
        
        for row in rows:
            kode_barang = row['kode_barang']
            nama_barang = row['nama_barang'] or kode_barang
            satuan = row['satuan'] or 'pcs'
            jumlah_terjual = int(row['jumlah_terjual'] or 0)
            rata_harga_jual = int(row['rata_harga_jual'] or 0)
            harga_jual_tertinggi = int(row['harga_jual_tertinggi'] or 0)
            harga_jual_terendah = int(row['harga_jual_terendah'] or 0)
            total_hpp = int(row['total_hpp'] or 0)
            total_diskon = int(row['total_diskon'] or 0)
            total_pendapatan = int(row['total_pendapatan'] or 0)
            
            # Perhitungan laba
            laba_kotor = total_pendapatan - total_hpp
            laba_bersih = laba_kotor - total_diskon
            
            # Perhitungan laba
            # Catatan: dp.total sudah bersih setelah diskon item
            laba_kotor = total_pendapatan - total_hpp
            laba_bersih = laba_kotor
            persentase_laba = (laba_bersih / total_pendapatan * 100) if total_pendapatan > 0 else 0

            detail_laporan.append({
                'kode_barang': kode_barang,
                'nama_barang': nama_barang,
                'satuan': satuan,
                'jumlah_terjual': jumlah_terjual,
                'rata_harga_jual': rata_harga_jual,
                'harga_jual_tertinggi': harga_jual_tertinggi,
                'harga_jual_terendah': harga_jual_terendah,
                'total_hpp': total_hpp,
                'total_pendapatan': total_pendapatan,
                'laba_kotor': laba_kotor,
                'total_diskon': total_diskon,
                'laba_bersih': laba_bersih,
                'persentase_laba': round(persentase_laba, 2)
            })
            
            # Akumulasi total
            total_keseluruhan['jumlah_terjual'] += jumlah_terjual
        # Catatan: total_summary sudah dihitung dari detail_penjualan (pendapatan per item)
            total_keseluruhan['total_hpp'] += total_hpp
            total_keseluruhan['total_pendapatan'] += total_pendapatan
            total_keseluruhan['total_laba_kotor'] += laba_kotor
            total_keseluruhan['total_diskon'] += total_diskon
            total_keseluruhan['total_laba_bersih'] += laba_bersih
        
        # Hitung persentase total
        total_keseluruhan['persentase_laba'] = (
            (total_keseluruhan['total_laba_bersih'] / total_keseluruhan['total_pendapatan'] * 100) 
            if total_keseluruhan['total_pendapatan'] > 0 else 0
        )
        
        cur.close()
        conn.close()
        
        return jsonify({
            "error": False,
            "periode": periode_text,
            "detail": detail_laporan,
            "summary": total_keseluruhan,
            "jumlah_barang": len(rows)
        })
        
    except Exception as e:
        tb = traceback.format_exc()
        print("❌ ERROR in laporan_laba_rugi_a4_data:")
        print(tb)
        return jsonify({
            "error": True,
            "message": f"Database error: {str(e)}",
            "trace": tb
        }), 500
# ===============================
# ===== LAPORAN LABA RUGI A4 AUTO-PRINT ====
# ===============================
@app.route("/laporan/laba-rugi-a4/print")
@login_required
def laporan_laba_rugi_a4_print():
    """Halaman laporan laba rugi A4 dengan auto-print"""
    # Ambil parameter dari URL
    periode = request.args.get('periode', 'bulan')
    tanggal_mulai = request.args.get('tanggal_mulai')
    tanggal_selesai = request.args.get('tanggal_selesai')
    
    return render_template(
        'laporan_laba_rugi_a4.html',
        nama_petugas=session.get('nama_petugas'),
        periode=periode,
        tanggal_mulai=tanggal_mulai,
        tanggal_selesai=tanggal_selesai,
        auto_print=True  # Tambahkan parameter untuk auto-print
    )
# ===============================
# ===== Helper: Generate Kode Supplier
# ===============================
def generate_kode_supplier():
    """Generate kode supplier unik dengan format SUP-XXXXXX"""
    conn = get_db()
    cur = conn.cursor()
    
    while True:
        # Generate random 6 digit alphanumeric
        random_code = ''.join(random.choices(string.ascii_uppercase + string.digits, k=6))
        kode = f"SUP-{random_code}"
        
        # Check if code already exists
        cur.execute("SELECT COUNT(*) FROM supplier WHERE kode_supplier = %s", (kode,))
        if cur.fetchone()[0] == 0:
            cur.close()
            conn.close()
            return kode

# ===============================
# ===== API LIST SUPPLIER =======
# ===============================
@app.route("/api/supplier", methods=["GET"])
@login_required
def api_list_supplier():
    """Get list semua supplier dengan statistik"""
    try:
        conn = get_db()
        cur = conn.cursor(dictionary=True)
        
        # Get all suppliers
        cur.execute("""
            SELECT 
                id_supplier,
                kode_supplier,
                nama_supplier,
                nama_kontak,
                telepon,
                email,
                alamat,
                keterangan,
                status,
                dibuat_pada,
                diperbarui_pada
            FROM supplier
            ORDER BY nama_supplier ASC
        """)
        suppliers = cur.fetchall()
        
        # Convert datetime to string
        for s in suppliers:
            if s.get('dibuat_pada'):
                s['dibuat_pada'] = s['dibuat_pada'].strftime('%Y-%m-%d %H:%M:%S')
            if s.get('diperbarui_pada'):
                s['diperbarui_pada'] = s['diperbarui_pada'].strftime('%Y-%m-%d %H:%M:%S')
        
        # Get statistics
        # Total supplier
        total_supplier = len(suppliers)
        
        # Supplier aktif
        supplier_aktif = len([s for s in suppliers if s['status'] == 'aktif'])
        
        # Transaksi bulan ini
        now = datetime.now()
        current_month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        cur.execute("""
            SELECT COUNT(*) as total
            FROM pembelian
            WHERE tanggal >= %s AND id_supplier IS NOT NULL
        """, (current_month_start,))
        transaksi_bulan_ini = cur.fetchone()['total']
        
        # Supplier baru (bulan ini)
        cur.execute("""
            SELECT COUNT(*) as total
            FROM supplier
            WHERE dibuat_pada >= %s
        """, (current_month_start,))
        supplier_baru = cur.fetchone()['total']
        
        cur.close()
        conn.close()
        
        return jsonify({
            "error": False,
            "suppliers": suppliers,
            "stats": {
                "total": total_supplier,
                "aktif": supplier_aktif,
                "transaksi_bulan_ini": transaksi_bulan_ini,
                "supplier_baru": supplier_baru
            }
        })
        
    except Exception as e:
        tb = traceback.format_exc()
        print(tb)
        return jsonify({"error": True, "message": str(e), "trace": tb}), 500

# ===============================
# ===== API GET SUPPLIER BY ID ==
# ===============================
@app.route("/api/supplier/<int:id_supplier>", methods=["GET"])
@login_required
def api_get_supplier(id_supplier):
    """Get detail supplier by ID"""
    try:
        conn = get_db()
        cur = conn.cursor(dictionary=True)
        
        cur.execute("""
            SELECT 
                id_supplier,
                kode_supplier,
                nama_supplier,
                nama_kontak,
                telepon,
                email,
                alamat,
                keterangan,
                status,
                dibuat_pada,
                diperbarui_pada
            FROM supplier
            WHERE id_supplier = %s
        """, (id_supplier,))
        
        supplier = cur.fetchone()
        cur.close()
        conn.close()
        
        if not supplier:
            return jsonify({"error": True, "message": "Supplier tidak ditemukan"}), 404
        
        # Convert datetime to string
        if supplier.get('dibuat_pada'):
            supplier['dibuat_pada'] = supplier['dibuat_pada'].strftime('%Y-%m-%d %H:%M:%S')
        if supplier.get('diperbarui_pada'):
            supplier['diperbarui_pada'] = supplier['diperbarui_pada'].strftime('%Y-%m-%d %H:%M:%S')
        
        return jsonify({
            "error": False,
            **supplier
        })
        
    except Exception as e:
        tb = traceback.format_exc()
        print(tb)
        return jsonify({"error": True, "message": str(e), "trace": tb}), 500

# ===============================
# ===== API TAMBAH SUPPLIER =====
# ===============================
@app.route("/api/supplier", methods=["POST"])
@login_required
def api_tambah_supplier():
    """Tambah supplier baru"""
    try:
        data = request.get_json(force=True)
        
        # Validasi input
        kode_supplier = data.get("kode_supplier", "").strip()
        nama_supplier = data.get("nama_supplier", "").strip()
        nama_kontak = data.get("nama_kontak", "").strip()
        telepon = data.get("telepon", "").strip()
        email = data.get("email", "").strip()
        alamat = data.get("alamat", "").strip()
        keterangan = data.get("keterangan", "").strip()
        status = data.get("status", "aktif")
        
        # Validasi wajib
        if not nama_supplier:
            return jsonify({"error": True, "message": "Nama supplier wajib diisi!"}), 400
        
        if not telepon:
            return jsonify({"error": True, "message": "Telepon wajib diisi!"}), 400
        
        if len(telepon) < 10 or len(telepon) > 15:
            return jsonify({"error": True, "message": "Nomor telepon tidak valid (10-15 digit)!"}), 400
        
        if not alamat:
            return jsonify({"error": True, "message": "Alamat wajib diisi!"}), 400
        
        # Validasi email jika diisi
        if email:
            import re
            email_pattern = r'^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$'
            if not re.match(email_pattern, email):
                return jsonify({"error": True, "message": "Format email tidak valid!"}), 400
        
        conn = get_db()
        cur = conn.cursor(dictionary=True)
        
        # Generate kode jika tidak diisi
        if not kode_supplier:
            kode_supplier = generate_kode_supplier()
        else:
            # Cek apakah kode sudah digunakan
            cur.execute("SELECT COUNT(*) as total FROM supplier WHERE kode_supplier = %s", (kode_supplier,))
            if cur.fetchone()['total'] > 0:
                cur.close()
                conn.close()
                return jsonify({"error": True, "message": f"Kode supplier '{kode_supplier}' sudah digunakan!"}), 400
        
        # Insert supplier
        cur.execute("""
            INSERT INTO supplier 
            (kode_supplier, nama_supplier, nama_kontak, telepon, email, alamat, keterangan, status)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        """, (kode_supplier, nama_supplier, nama_kontak or None, telepon, 
              email or None, alamat, keterangan or None, status))
        
        id_supplier = cur.lastrowid
        conn.commit()
        cur.close()
        conn.close()
        
        return jsonify({
            "error": False,
            "message": "✅ Supplier berhasil ditambahkan!",
            "id_supplier": id_supplier,
            "kode_supplier": kode_supplier
        })
        
    except Exception as e:
        tb = traceback.format_exc()
        print(tb)
        return jsonify({"error": True, "message": str(e), "trace": tb}), 500

# ===============================
# ===== API UPDATE SUPPLIER =====
# ===============================
@app.route("/api/supplier/<int:id_supplier>", methods=["PUT"])
@login_required
def api_update_supplier(id_supplier):
    """Update data supplier"""
    try:
        data = request.get_json(force=True)
        
        # Validasi input
        kode_supplier = data.get("kode_supplier", "").strip()
        nama_supplier = data.get("nama_supplier", "").strip()
        nama_kontak = data.get("nama_kontak", "").strip()
        telepon = data.get("telepon", "").strip()
        email = data.get("email", "").strip()
        alamat = data.get("alamat", "").strip()
        keterangan = data.get("keterangan", "").strip()
        status = data.get("status", "aktif")
        
        # Validasi wajib
        if not kode_supplier:
            return jsonify({"error": True, "message": "Kode supplier wajib diisi!"}), 400
        
        if not nama_supplier:
            return jsonify({"error": True, "message": "Nama supplier wajib diisi!"}), 400
        
        if not telepon:
            return jsonify({"error": True, "message": "Telepon wajib diisi!"}), 400
        
        if len(telepon) < 10 or len(telepon) > 15:
            return jsonify({"error": True, "message": "Nomor telepon tidak valid (10-15 digit)!"}), 400
        
        if not alamat:
            return jsonify({"error": True, "message": "Alamat wajib diisi!"}), 400
        
        # Validasi email jika diisi
        if email:
            import re
            email_pattern = r'^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$'
            if not re.match(email_pattern, email):
                return jsonify({"error": True, "message": "Format email tidak valid!"}), 400
        
        # Validasi status
        if status not in ['aktif', 'nonaktif']:
            return jsonify({
                "error": True, 
                "message": "Status tidak valid! Pilih: aktif atau nonaktif"
            }), 400
        
        conn = get_db()
        cur = conn.cursor(dictionary=True)
        
        # Cek apakah supplier exists
        cur.execute("SELECT id_supplier FROM supplier WHERE id_supplier = %s", (id_supplier,))
        if not cur.fetchone():
            cur.close()
            conn.close()
            return jsonify({"error": True, "message": "Supplier tidak ditemukan!"}), 404
        
        # Cek apakah kode sudah digunakan supplier lain
        cur.execute("""
            SELECT COUNT(*) as total 
            FROM supplier 
            WHERE kode_supplier = %s AND id_supplier != %s
        """, (kode_supplier, id_supplier))
        
        if cur.fetchone()['total'] > 0:
            cur.close()
            conn.close()
            return jsonify({"error": True, "message": f"Kode supplier '{kode_supplier}' sudah digunakan supplier lain!"}), 400
        
        # Cek apakah nama sudah digunakan supplier lain
        cur.execute("""
            SELECT COUNT(*) as total 
            FROM supplier 
            WHERE nama_supplier = %s AND id_supplier != %s
        """, (nama_supplier, id_supplier))
        
        if cur.fetchone()['total'] > 0:
            cur.close()
            conn.close()
            return jsonify({"error": True, "message": f"Nama supplier '{nama_supplier}' sudah digunakan supplier lain!"}), 400
        
        # Update supplier
        cur.execute("""
            UPDATE supplier SET
                kode_supplier = %s,
                nama_supplier = %s,
                nama_kontak = %s,
                telepon = %s,
                email = %s,
                alamat = %s,
                keterangan = %s,
                status = %s
            WHERE id_supplier = %s
        """, (kode_supplier, nama_supplier, nama_kontak or None, telepon, 
              email or None, alamat, keterangan or None, status, id_supplier))
        
        conn.commit()
        cur.close()
        conn.close()
        
        return jsonify({
            "error": False,
            "message": "✅ Supplier berhasil diupdate!"
        })
        
    except Exception as e:
        tb = traceback.format_exc()
       

        print(tb)
        return jsonify({"error": True, "message": str(e), "trace": tb}), 500

# ===============================
# ===== API HAPUS SUPPLIER ======
# ===============================
@app.route("/api/supplier/<int:id_supplier>", methods=["DELETE"])
@login_required
def api_hapus_supplier(id_supplier):
    """Hapus supplier"""
    try:
        conn = get_db()
        cur = conn.cursor(dictionary=True)
        
        # Cek apakah supplier exists
        cur.execute("""
            SELECT kode_supplier, nama_supplier 
            FROM supplier 
            WHERE id_supplier = %s
        """, (id_supplier,))
        
        supplier = cur.fetchone()
        if not supplier:
            cur.close()
            conn.close()
            return jsonify({"error": True, "message": "Supplier tidak ditemukan!"}), 404
        
        # Cek apakah supplier punya transaksi pembelian
        cur.execute("""
            SELECT COUNT(*) as total 
            FROM pembelian 
            WHERE id_supplier = %s
        """, (id_supplier,))
        
        total_transaksi = cur.fetchone()['total']
        
        if total_transaksi > 0:
            cur.close()
            conn.close()
            return jsonify({
                "error": True, 
                "message": f"Supplier '{supplier['nama_supplier']}' tidak bisa dihapus karena memiliki {total_transaksi} transaksi pembelian!"
            }), 400
        
        # Hapus supplier
        cur.execute("DELETE FROM supplier WHERE id_supplier = %s", (id_supplier,))
        conn.commit()
        cur.close()
        conn.close()
        
        return jsonify({
            "error": False,
            "message": f"✅ Supplier '{supplier['nama_supplier']}' berhasil dihapus!"
        })
        
    except Exception as e:
        tb = traceback.format_exc()
        print(tb)
        return jsonify({"error": True, "message": str(e), "trace": tb}), 500

# Tambahkan setelah API Customer

# ===============================
# ===== Helper: Generate Kode Kategori
# ===============================
def generate_kode_kategori():
    """Generate kode kategori unik dengan format KAT-XXX"""
    conn = get_db()
    cur = conn.cursor()
    
    # Cari nomor urut terakhir
    cur.execute("SELECT kode_kategori FROM kategori WHERE kode_kategori LIKE 'KAT-%' ORDER BY kode_kategori DESC LIMIT 1")
    last = cur.fetchone()
    
    if last:
        # Extract nomor dari kode terakhir
        try:
            last_num = int(last[0].split('-')[1])
            new_num = last_num + 1
        except:
            new_num = 1
    else:
        new_num = 1
    
    kode = f"KAT-{new_num:03d}"
    
    cur.close()
    conn.close()
    return kode

# ===============================
# ===== API LIST KATEGORI =======
# ===============================
@app.route("/api/kategori", methods=["GET"])
@login_required
def api_list_kategori():
    """Get list semua kategori dengan jumlah produk"""
    try:
        conn = get_db()
        cur = conn.cursor(dictionary=True)
        
        # Get all categories with product count
        cur.execute("""
            SELECT 
                k.id_kategori,
                k.kode_kategori,
                k.nama_kategori,
                k.icon_kategori,
                k.deskripsi,
                k.dibuat_pada,
                k.diperbarui_pada,
                COUNT(b.id_barang) as jumlah_produk
            FROM kategori k
            LEFT JOIN barang b ON k.id_kategori = b.id_kategori
            GROUP BY k.id_kategori, k.kode_kategori, k.nama_kategori, k.icon_kategori, 
                     k.deskripsi, k.dibuat_pada, k.diperbarui_pada
            ORDER BY k.nama_kategori ASC
        """)
        kategoris = cur.fetchall()
        
        # Convert datetime to string
        for kat in kategoris:
            if kat.get('dibuat_pada'):
                kat['dibuat_pada'] = kat['dibuat_pada'].strftime('%Y-%m-%d %H:%M:%S')
            if kat.get('diperbarui_pada'):
                kat['diperbarui_pada'] = kat['diperbarui_pada'].strftime('%Y-%m-%d %H:%M:%S')
            kat['jumlah_produk'] = int(kat['jumlah_produk'] or 0)
        
        cur.close()
        conn.close()
        
        return jsonify({
            "error": False,
            "kategoris": kategoris,
            "total": len(kategoris)
        })
        
    except Exception as e:
        tb = traceback.format_exc()
        print(tb)
        return jsonify({"error": True, "message": str(e), "trace": tb}), 500

# ===============================
# ===== API GET KATEGORI BY ID ==
# ===============================
@app.route("/api/kategori/<int:id_kategori>", methods=["GET"])
@login_required
def api_get_kategori(id_kategori):
    """Get detail kategori by ID"""
    try:
        conn = get_db()
        cur = conn.cursor(dictionary=True)
        
        cur.execute("""
            SELECT 
                k.id_kategori,
                k.kode_kategori,
                k.nama_kategori,
                k.icon_kategori,
                k.deskripsi,
                k.dibuat_pada,
                k.diperbarui_pada,
                COUNT(b.id_barang) as jumlah_produk
            FROM kategori k
            LEFT JOIN barang b ON k.id_kategori = b.id_kategori
            WHERE k.id_kategori = %s
            GROUP BY k.id_kategori, k.kode_kategori, k.nama_kategori, k.icon_kategori, 
                     k.deskripsi, k.dibuat_pada, k.diperbarui_pada
        """, (id_kategori,))
        
        kategori = cur.fetchone()
        cur.close()
        conn.close()
        
        if not kategori:
            return jsonify({"error": True, "message": "Kategori tidak ditemukan"}), 404
        
        # Convert datetime to string
        if kategori.get('dibuat_pada'):
            kategori['dibuat_pada'] = kategori['dibuat_pada'].strftime('%Y-%m-%d %H:%M:%S')
        if kategori.get('diperbarui_pada'):
            kategori['diperbarui_pada'] = kategori['diperbarui_pada'].strftime('%Y-%m-%d %H:%M:%S')
        kategori['jumlah_produk'] = int(kategori['jumlah_produk'] or 0)
        
        return jsonify({
            "error": False,
            **kategori
        })
        
    except Exception as e:
        tb = traceback.format_exc()
        print(tb)
        return jsonify({"error": True, "message": str(e), "trace": tb}), 500

# ===============================
# ===== API TAMBAH KATEGORI =====
# ===============================
@app.route("/api/kategori", methods=["POST"])
@login_required
def api_tambah_kategori():
    """Tambah kategori baru"""
    try:
        data = request.get_json(force=True)
        
        # Validasi input
        kode_kategori = data.get("kode_kategori", "").strip()
        nama_kategori = data.get("nama_kategori", "").strip()
        icon_kategori = data.get("icon_kategori", "").strip()
        deskripsi = data.get("deskripsi", "").strip()
        
        # Validasi wajib
        if not nama_kategori:
            return jsonify({"error": True, "message": "Nama kategori wajib diisi!"}), 400
        
        conn = get_db()
        cur = conn.cursor(dictionary=True)
        
        # Generate kode jika tidak diisi
        if not kode_kategori:
            kode_kategori = generate_kode_kategori()
        else:
            # Cek apakah kode sudah digunakan
            cur.execute("SELECT COUNT(*) as total FROM kategori WHERE kode_kategori = %s", (kode_kategori,))
            if cur.fetchone()['total'] > 0:
                cur.close()
                conn.close()
                return jsonify({"error": True, "message": f"Kode kategori '{kode_kategori}' sudah digunakan!"}), 400
        
        # Cek apakah nama sudah digunakan
        cur.execute("SELECT COUNT(*) as total FROM kategori WHERE nama_kategori = %s", (nama_kategori,))
        if cur.fetchone()['total'] > 0:
            cur.close()
            conn.close()
            return jsonify({"error": True, "message": f"Nama kategori '{nama_kategori}' sudah digunakan!"}), 400
        
        # Insert kategori
        cur.execute("""
            INSERT INTO kategori 
            (kode_kategori, nama_kategori, icon_kategori, deskripsi)
            VALUES (%s, %s, %s, %s)
        """, (kode_kategori, nama_kategori, icon_kategori or None, deskripsi or None))
        
        id_kategori = cur.lastrowid
        conn.commit()
        cur.close()
        conn.close()
        
        return jsonify({
            "error": False,
            "message": "✅ Kategori berhasil ditambahkan!",
            "id_kategori": id_kategori,
            "kode_kategori": kode_kategori
        })
        
    except Exception as e:
        tb = traceback.format_exc()
        print(tb)
        return jsonify({"error": True, "message": str(e), "trace": tb}), 500

# ===============================
# ===== API UPDATE KATEGORI =====
# ===============================
@app.route("/api/kategori/<int:id_kategori>", methods=["PUT"])
@login_required
def api_update_kategori(id_kategori):
    """Update data kategori"""
    try:
        data = request.get_json(force=True)
        
        # Validasi input
        kode_kategori = data.get("kode_kategori", "").strip()
        nama_kategori = data.get("nama_kategori", "").strip()
        icon_kategori = data.get("icon_kategori", "").strip()
        deskripsi = data.get("deskripsi", "").strip()
        
        # Validasi wajib
        if not kode_kategori:
            return jsonify({"error": True, "message": "Kode kategori wajib diisi!"}), 400
        
        if not nama_kategori:
            return jsonify({"error": True, "message": "Nama kategori wajib diisi!"}), 400
        
        conn = get_db()
        cur = conn.cursor(dictionary=True)
        
        # Cek apakah kategori exists
        cur.execute("SELECT id_kategori FROM kategori WHERE id_kategori = %s", (id_kategori,))
        if not cur.fetchone():
            cur.close()
            conn.close()
            return jsonify({"error": True, "message": "Kategori tidak ditemukan!"}), 404
        
        # Cek apakah kode sudah digunakan kategori lain
        cur.execute("""
            SELECT COUNT(*) as total 
            FROM kategori 
            WHERE kode_kategori = %s AND id_kategori != %s
        """, (kode_kategori, id_kategori))
        
        if cur.fetchone()['total'] > 0:
            cur.close()
            conn.close()
            return jsonify({"error": True, "message": f"Kode kategori '{kode_kategori}' sudah digunakan kategori lain!"}), 400
        
        # Cek apakah nama sudah digunakan kategori lain
        cur.execute("""
            SELECT COUNT(*) as total 
            FROM kategori 
            WHERE nama_kategori = %s AND id_kategori != %s
        """, (nama_kategori, id_kategori))
        
        if cur.fetchone()['total'] > 0:
            cur.close()
            conn.close()
            return jsonify({"error": True, "message": f"Nama kategori '{nama_kategori}' sudah digunakan kategori lain!"}), 400
        
        # Update kategori
        cur.execute("""
            UPDATE kategori SET
                kode_kategori = %s,
                nama_kategori = %s,
                icon_kategori = %s,
                deskripsi = %s
            WHERE id_kategori = %s
        """, (kode_kategori, nama_kategori, icon_kategori or None, 
              deskripsi or None, id_kategori))
        
        conn.commit()
        cur.close()
        conn.close()
        
        return jsonify({
            "error": False,
            "message": "✅ Kategori berhasil diupdate!"
        })
        
    except Exception as e:
        tb = traceback.format_exc()
        print(tb)
        return jsonify({"error": True, "message": str(e), "trace": tb}), 500

# ===============================
# ===== API HAPUS KATEGORI ======
# ===============================
@app.route("/api/kategori/<int:id_kategori>", methods=["DELETE"])
@login_required
def api_hapus_kategori(id_kategori):
    """Hapus kategori"""
    try:
        conn = get_db()
        cur = conn.cursor(dictionary=True)
        
        # Cek apakah kategori exists
        cur.execute("""
            SELECT kode_kategori, nama_kategori 
            FROM kategori 
            WHERE id_kategori = %s
        """, (id_kategori,))
        
        kategori = cur.fetchone()
        if not kategori:
            cur.close()
            conn.close()
            return jsonify({"error": True, "message": "Kategori tidak ditemukan!"}), 404
        
        # Cek apakah kategori punya produk
        cur.execute("""
            SELECT COUNT(*) as total 
            FROM barang 
            WHERE id_kategori = %s
        """, (id_kategori,))
        
        total_produk = cur.fetchone()['total']
        
        if total_produk > 0:
            cur.close()
            conn.close()
            return jsonify({
                "error": True, 
                "message": f"Kategori '{kategori['nama_kategori']}' tidak bisa dihapus karena memiliki {total_produk} produk!\n\nHapus atau pindahkan produk terlebih dahulu."
            }), 400
        
        # Hapus kategori
        cur.execute("DELETE FROM kategori WHERE id_kategori = %s", (id_kategori,))
        conn.commit()
        cur.close()
        conn.close()
        
        return jsonify({
            "error": False,
            "message": f"✅ Kategori '{kategori['nama_kategori']}' berhasil dihapus!"
        })
        
    except Exception as e:
        tb = traceback.format_exc()
        print(tb)
        return jsonify({"error": True, "message": str(e), "trace": tb}), 500

# ===============================
# ===== API GET KATEGORI FOR SELECT
# ===============================
@app.route("/api/kategori/select", methods=["GET"])
@login_required
def api_kategori_select():
    """Get list kategori untuk dropdown/select"""
    try:
        conn = get_db()
        cur = conn.cursor(dictionary=True)
        
        cur.execute("""
            SELECT 
                id_kategori,
                kode_kategori,
                nama_kategori,
                icon_kategori
            FROM kategori
            ORDER BY nama_kategori ASC
        """)
        kategoris = cur.fetchall()
        
        cur.close()
        conn.close()
        
        return jsonify({
            "error": False,
            "kategoris": kategoris
        })
        
    except Exception as e:
        tb = traceback.format_exc()
        print(tb)
        return jsonify({"error": True, "message": str(e), "trace": tb}), 500

# Tambahkan di app.py setelah route /api/list_barang

# ===============================
# ===== API UPDATE BARANG =======
# ===============================
@app.route("/api/update_barang", methods=["POST"])
@login_required
def api_update_barang():
    """Update data barang (kode, nama, barcode)"""
    try:
        data = request.get_json(force=True)
        
        kode_barang_lama = data.get("kode_barang_lama", "").strip()
        kode_barang_baru = data.get("kode_barang_baru", "").strip()
        nama_barang = data.get("nama_barang", "").strip()
        barcode = data.get("barcode")
        
        if not kode_barang_lama or not kode_barang_baru or not nama_barang:
            return jsonify({"error": True, "message": "Data tidak lengkap!"}), 400
        
        # Validasi barcode jika diisi
        if barcode:
            barcode = barcode.strip()
            if not barcode.isdigit():
                return jsonify({"error": True, "message": "Barcode harus berupa angka!"}), 400
            
            if len(barcode) != 13:
                return jsonify({"error": True, "message": "Barcode harus 13 digit!"}), 400
        
        conn = get_db()
        cur = conn.cursor(dictionary=True)
        
        # Cek apakah barang exists
        cur.execute("SELECT id_barang FROM barang WHERE kode_barang = %s", (kode_barang_lama,))
        barang = cur.fetchone()
        
        if not barang:
            cur.close()
            conn.close()
            return jsonify({"error": True, "message": "Barang tidak ditemukan!"}), 404
        
        id_barang = barang['id_barang']
        
        # Jika kode barang berubah, cek apakah kode baru sudah digunakan
        if kode_barang_lama != kode_barang_baru:
            cur.execute("SELECT COUNT(*) as total FROM barang WHERE kode_barang = %s", (kode_barang_baru,))
            if cur.fetchone()['total'] > 0:
                cur.close()
                conn.close()
                return jsonify({"error": True, "message": f"Kode barang '{kode_barang_baru}' sudah digunakan!"}), 400
        
        # Jika barcode diisi, cek apakah sudah digunakan barang lain
        if barcode:
            cur.execute("""
                SELECT kode_barang, nama_barang 
                FROM barang 
                WHERE barcode = %s AND id_barang != %s
            """, (barcode, id_barang))
            existing = cur.fetchone()
            
            if existing:
                cur.close()
                conn.close()
                return jsonify({
                    "error": True, 
                    "message": f"Barcode sudah digunakan oleh: {existing['nama_barang']} ({existing['kode_barang']})"
                }), 400
        
        # Update barang
        cur.execute("""
            UPDATE barang 
            SET kode_barang = %s, nama_barang = %s, barcode = %s
            WHERE id_barang = %s
        """, (kode_barang_baru, nama_barang, barcode if barcode else None, id_barang))
        
        conn.commit()
        cur.close()
        conn.close()
        
        return jsonify({
            "error": False,
            "message": "✅ Data barang berhasil diupdate!"
        })
        
    except Exception as e:
        tb = traceback.format_exc()
        print(tb)
        return jsonify({"error": True, "message": str(e), "trace": tb}), 500

# ===============================
# ===== API HAPUS BARANG ========
# ===============================
@app.route("/api/hapus_barang/<kode_barang>", methods=["DELETE"])
@login_required
def api_hapus_barang(kode_barang):
    """Hapus barang beserta semua detail_barang nya"""
    try:
        conn = get_db()
        cur = conn.cursor(dictionary=True)
        
        # Cek apakah barang exists
        cur.execute("""
            SELECT id_barang, kode_barang, nama_barang 
            FROM barang 
            WHERE kode_barang = %s
        """, (kode_barang,))
        
        barang = cur.fetchone()
        if not barang:
            cur.close()
            conn.close()
            return jsonify({"error": True, "message": "Barang tidak ditemukan!"}), 404
        
        id_barang = barang['id_barang']
        
        # Cek apakah barang punya transaksi penjualan
        cur.execute("""
            SELECT COUNT(*) as total 
            FROM detail_penjualan dp
            JOIN detail_barang db ON dp.id_detail = db.id_detail
            WHERE db.id_barang = %s
        """, (id_barang,))
        
        total_penjualan = cur.fetchone()['total']
        
        # Cek apakah barang punya transaksi pembelian
        cur.execute("""
            SELECT COUNT(*) as total 
            FROM detail_pembelian dp
            JOIN detail_barang db ON dp.id_detail = db.id_detail
            WHERE db.id_barang = %s
        """, (id_barang,))
        
        total_pembelian = cur.fetchone()['total']
        
        if total_penjualan > 0 or total_pembelian > 0:
            cur.close()
            conn.close()
            return jsonify({
                "error": True, 
                "message": f"Barang '{barang['nama_barang']}' tidak bisa dihapus karena memiliki riwayat transaksi!\n\nPenjualan: {total_penjualan} transaksi\nPembelian: {total_pembelian} transaksi"
            }), 400
        
        # Hapus semua detail_barang
        cur.execute("DELETE FROM detail_barang WHERE id_barang = %s", (id_barang,))
        
        # Hapus barang
        cur.execute("DELETE FROM barang WHERE id_barang = %s", (id_barang,))
        
        conn.commit()
        cur.close()
        conn.close()
        
        return jsonify({
            "error": False,
            "message": f"✅ Barang '{barang['nama_barang']}' berhasil dihapus!"
        })
        
    except Exception as e:
        tb = traceback.format_exc()
        print(tb)
        return jsonify({"error": True, "message": str(e), "trace": tb}), 500

# ===============================
# ===== API GET PRODUK BY KATEGORI
# ===============================
@app.route("/api/kategori/<int:id_kategori>/produk", methods=["GET"])
@login_required
def api_get_produk_kategori(id_kategori):
    """Get list produk dalam kategori tertentu"""
    try:
        conn = get_db()
        cur = conn.cursor(dictionary=True)
        
        cur.execute("""
            SELECT 
                b.id_barang,
                b.kode_barang,
                b.nama_barang,
                b.barcode,
                COALESCE(MAX(d.harga_jual), 0) as harga_jual,
                COALESCE(SUM(d.stok), 0) as stok
            FROM barang b
            LEFT JOIN detail_barang d ON b.id_barang = d.id_barang
            WHERE b.id_kategori = %s
            GROUP BY b.id_barang, b.kode_barang, b.nama_barang, b.barcode
            ORDER BY b.nama_barang ASC
        """, (id_kategori,))
        
        produk = cur.fetchall()
        
        # Convert data
        for p in produk:
            p['harga_jual'] = int(p['harga_jual'] or 0)
            p['stok'] = int(p['stok'] or 0)
        
        cur.close()
        conn.close()
        
        return jsonify({
            "error": False,
            "produk": produk
        })
        
    except Exception as e:
        tb = traceback.format_exc()
        print(tb)
        return jsonify({"error": True, "message": str(e), "trace": tb}), 500

# ===============================
# ===== API GET PRODUK TANPA KATEGORI
# ===============================
@app.route("/api/produk/tanpa-kategori", methods=["GET"])
@login_required
def api_produk_tanpa_kategori():
    """Get list produk yang belum punya kategori"""
    try:
        conn = get_db()
        cur = conn.cursor(dictionary=True)
        
        cur.execute("""
            SELECT 
                id_barang,
                kode_barang,
                nama_barang,
                barcode
            FROM barang
            WHERE id_kategori IS NULL
            ORDER BY nama_barang ASC
        """)
        
        produk = cur.fetchall()
        cur.close()
        conn.close()
        
        return jsonify({
            "error": False,
            "produk": produk
        })
        
    except Exception as e:
        tb = traceback.format_exc()
        print(tb)
        return jsonify({"error": True, "message": str(e), "trace": tb}), 500

# ===============================
# ===== API TAMBAH PRODUK KE KATEGORI
# ===============================
@app.route("/api/kategori/<int:id_kategori>/tambah-produk", methods=["POST"])
@login_required
def api_tambah_produk_ke_kategori(id_kategori):
    """Tambahkan produk ke kategori"""
    try:
        data = request.get_json(force=True)
        id_barang = data.get("id_barang")
        
        if not id_barang:
            return jsonify({"error": True, "message": "ID barang tidak valid!"}), 400
        
        conn = get_db()
        cur = conn.cursor(dictionary=True)
        
        # Update kategori barang
        cur.execute("""
            UPDATE barang 
            SET id_kategori = %s 
            WHERE id_barang = %s
        """, (id_kategori, id_barang))
        
        conn.commit()
        cur.close()
        conn.close()
        
        return jsonify({
            "error": False,
            "message": "✅ Produk berhasil ditambahkan ke kategori!"
        })
        
    except Exception as e:
        tb = traceback.format_exc()
        print(tb)
        return jsonify({"error": True, "message": str(e), "trace": tb}), 500

# ===============================
# ===== API HAPUS PRODUK DARI KATEGORI
# ===============================
@app.route("/api/kategori/hapus-produk/<int:id_barang>", methods=["DELETE"])
@login_required
def api_hapus_produk_dari_kategori(id_barang):
    """Hapus produk dari kategori (set ke NULL)"""
    try:
        conn = get_db()
        cur = conn.cursor()
        
        cur.execute("""
            UPDATE barang 
            SET id_kategori = NULL 
            WHERE id_barang = %s
        """, (id_barang,))
        
        conn.commit()
        cur.close()
        conn.close()
        
        return jsonify({
            "error": False,
            "message": "✅ Produk berhasil dihapus dari kategori!"
        })
        
    except Exception as e:
        tb = traceback.format_exc()
        print(tb)
        return jsonify({"error": True, "message": str(e), "trace": tb}), 500

# ===============================
# ===== API LIST PETUGAS ========
# ===============================
@app.route("/api/petugas", methods=["GET"])
@login_required
def api_list_petugas():
    """Get list semua petugas"""
    try:
        conn = get_db()
        cur = conn.cursor(dictionary=True)
        
        cur.execute("""
            SELECT 
                id_petugas,
                nama_petugas,
                username,
                telepon,
                email,
                alamat,
                jabatan,
                status,
                dibuat_pada,
                diperbarui_pada
            FROM petugas
            ORDER BY nama_petugas ASC
        """)
        petugas_list = cur.fetchall()
        
        # Convert datetime to string
        for p in petugas_list:
            if p.get('dibuat_pada'):
                p['dibuat_pada'] = p['dibuat_pada'].strftime('%Y-%m-%d %H:%M:%S')
            if p.get('diperbarui_pada'):
                p['diperbarui_pada'] = p['diperbarui_pada'].strftime('%Y-%m-%d %H:%M:%S')
        
        cur.close()
        conn.close()
        
        return jsonify({
            "error": False,
            "petugas": petugas_list,
            "total": len(petugas_list)
        })
        
    except Exception as e:
        tb = traceback.format_exc()
        print(tb)
        return jsonify({"error": True, "message": str(e), "trace": tb}), 500

# ===============================
# ===== API GET PETUGAS BY ID ===
# ===============================
@app.route("/api/petugas/<int:id_petugas>", methods=["GET"])
@login_required
def api_get_petugas(id_petugas):
    """Get detail petugas by ID"""
    try:
        conn = get_db()
        cur = conn.cursor(dictionary=True)
        
        cur.execute("""
            SELECT 
                id_petugas,
                nama_petugas,
                username,
                telepon,
                email,
                alamat,
                jabatan,
                status,
                dibuat_pada,
                diperbarui_pada
            FROM petugas
            WHERE id_petugas = %s
        """, (id_petugas,))
        
        petugas = cur.fetchone()
        cur.close()
        conn.close()
        
        if not petugas:
            return jsonify({"error": True, "message": "Petugas tidak ditemukan"}), 404
        
        # Convert datetime to string
        if petugas.get('dibuat_pada'):
            petugas['dibuat_pada'] = petugas['dibuat_pada'].strftime('%Y-%m-%d %H:%M:%S')
        if petugas.get('diperbarui_pada'):
            petugas['diperbarui_pada'] = petugas['diperbarui_pada'].strftime('%Y-%m-%d %H:%M:%S')
        
        return jsonify({
            "error": False,
            **petugas
        })
        
    except Exception as e:
        tb = traceback.format_exc()
        print(tb)
        return jsonify({"error": True, "message": str(e), "trace": tb}), 500

# ===============================
# ===== API TAMBAH PETUGAS ======
# ===============================
@app.route("/api/petugas", methods=["POST"])
@login_required
def api_tambah_petugas():
    """Tambah petugas baru"""
    try:
        data = request.get_json(force=True)
        
        # Validasi input
        nama_petugas = data.get("nama_petugas", "").strip()
        username = data.get("username", "").strip()
        password = data.get("password", "").strip()
        telepon_raw = data.get("telepon", "").strip()
        email = data.get("email", "").strip()
        alamat = data.get("alamat", "").strip()
        jabatan = data.get("jabatan", "kasir").strip()
        status = data.get("status", "aktif").strip()
        
        # Validasi wajib
        if not nama_petugas:
            return jsonify({"error": True, "message": "Nama petugas wajib diisi!"}), 400
        
        if not username:
            return jsonify({"error": True, "message": "Username wajib diisi!"}), 400
        
        if not password:
            return jsonify({"error": True, "message": "Password wajib diisi!"}), 400
        
        if len(password) < 6:
            return jsonify({"error": True, "message": "Password minimal 6 karakter!"}), 400
        
        # ✅ VALIDASI TELEPON - Bersihkan dari strip, spasi, dll
        if not telepon_raw:
            return jsonify({"error": True, "message": "Nomor telepon wajib diisi!"}), 400
        
        # Hapus semua karakter selain angka
        telepon_clean = ''.join(filter(str.isdigit, telepon_raw))
        
        # Validasi panjang
        if len(telepon_clean) < 10 or len(telepon_clean) > 15:
            return jsonify({
                "error": True,
                "message": f"Nomor telepon tidak valid! Harus 10-15 digit (Anda input: {len(telepon_clean)} digit)"
            }), 400

        cur.execute("SELECT COUNT(*) as total FROM petugas WHERE username = %s", (username,))
        if cur.fetchone()['total'] > 0:
            cur.close()
            conn.close()
            return jsonify({"error": True, "message": f"Username '{username}' sudah digunakan!"}), 400
        
        # Cek apakah telepon sudah digunakan
        # Inisialisasi koneksi dan cursor sebelum digunakan
        conn = get_db()
        cur = conn.cursor(dictionary=True)

        cur.execute("SELECT COUNT(*) as total FROM petugas WHERE telepon = %s", (telepon_clean,))
        if cur.fetchone()['total'] > 0:
            cur.close()
            conn.close()
            return jsonify({
                "error": True, 
                "message": f"Nomor telepon '{telepon_raw}' sudah terdaftar!"
            }), 400
        
        # Insert petugas dengan telepon yang sudah dibersihkan
        cur.execute("""
            INSERT INTO petugas 
            (nama_petugas, username, password, telepon, email, alamat, jabatan, status, dibuat_pada)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, NOW())
        """, (nama_petugas, username, password, telepon_clean, email or None, 
              alamat or None, jabatan, status))
        
        id_petugas = cur.lastrowid
        conn.commit()
        cur.close()
        conn.close()
        
        return jsonify({
            "error": False,
            "message": "✅ Petugas berhasil ditambahkan!",
            "id_petugas": id_petugas,
            "telepon": telepon_clean
        })
        
    except Exception as e:
        tb = traceback.format_exc()
        print(tb)
        return jsonify({"error": True, "message": str(e), "trace": tb}), 500

# ===============================
# ===== API UPDATE PETUGAS ======
# ===============================
@app.route("/api/petugas/<int:id_petugas>", methods=["PUT"])
@login_required
def api_update_petugas(id_petugas):
    """Update data petugas"""
    try:
        data = request.get_json(force=True)
        
        # Validasi input
        nama_petugas = data.get("nama_petugas", "").strip()
        username = data.get("username", "").strip()
        password = data.get("password", "").strip()
        telepon_raw = data.get("telepon", "").strip()
        email = data.get("email", "").strip()
        alamat = data.get("alamat", "").strip()
        jabatan = data.get("jabatan", "kasir").strip()
        status = data.get("status", "aktif").strip()
        
        # Validasi wajib
        if not nama_petugas:
            return jsonify({"error": True, "message": "Nama petugas wajib diisi!"}), 400
        
        if not username:
            return jsonify({"error": True, "message": "Username wajib diisi!"}), 400
        
        # ✅ VALIDASI TELEPON - Bersihkan dari strip, spasi, dll
        if not telepon_raw:
            return jsonify({"error": True, "message": "Nomor telepon wajib diisi!"}), 400
        
        # Hapus semua karakter selain angka
        telepon_clean = ''.join(filter(str.isdigit, telepon_raw))
        
        # Validasi panjang
        if len(telepon_clean) < 10 or len(telepon_clean) > 15:
            return jsonify({
                "error": True,
                "message": f"Nomor telepon tidak valid! Harus 10-15 digit (Anda input: {len(telepon_clean)} digit)"
            }), 400
        
        # Validasi awalan
        if not (telepon_clean.startswith('0') or telepon_clean.startswith('62')):
            return jsonify({
                "error": True, 
                "message": "Nomor telepon harus diawali dengan 0 atau 62"
            }), 400
        
        # Validasi password jika diisi
        if password and len(password) < 6:
            return jsonify({"error": True, "message": "Password minimal 6 karakter!"}), 400
        
        # Validasi email jika diisi
        if email:
            import re
            email_pattern = r'^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$'
            if not re.match(email_pattern, email):
                return jsonify({"error": True, "message": "Format email tidak valid!"}), 400
        
        # Validasi jabatan
        if jabatan not in ['admin', 'kasir', 'supervisor']:
            return jsonify({"error": True, "message": "Jabatan tidak valid!"}), 400
        
        # Validasi status
        if status not in ['aktif', 'nonaktif']:
            return jsonify({"error": True, "message": "Status tidak valid!"}), 400
        
        conn = get_db()
        cur = conn.cursor(dictionary=True)
        
        # Cek apakah petugas exists
        cur.execute("SELECT id_petugas FROM petugas WHERE id_petugas = %s", (id_petugas,))
        if not cur.fetchone():
            cur.close()
            conn.close()
            return jsonify({"error": True, "message": "Petugas tidak ditemukan!"}), 404
        
        # Cek apakah username sudah digunakan petugas lain
        cur.execute("""
            SELECT COUNT(*) as total 
            FROM petugas 
            WHERE username = %s AND id_petugas != %s
        """, (username, id_petugas))
        
        if cur.fetchone()['total'] > 0:
            cur.close()
            conn.close()
            return jsonify({
                "error": True, 
                "message": f"Username '{username}' sudah digunakan petugas lain!"
            }), 400
        
        # Cek apakah telepon sudah digunakan petugas lain
        cur.execute("""
            SELECT COUNT(*) as total 
            FROM petugas 
            WHERE telepon = %s AND id_petugas != %s
        """, (telepon_clean, id_petugas))
        
        if cur.fetchone()['total'] > 0:
            cur.close()
            conn.close()
            return jsonify({
                "error": True, 
                "message": f"Nomor telepon '{telepon_raw}' sudah terdaftar untuk petugas lain!"
            }), 400
        
        # Update petugas
        if password:
            # Update dengan password baru
            cur.execute("""
                UPDATE petugas SET
                    nama_petugas = %s,
                    username = %s,
                    password = %s,
                    telepon = %s,
                    email = %s,
                    alamat = %s,
                    jabatan = %s,
                    status = %s,
                    diperbarui_pada = NOW()
                WHERE id_petugas = %s
            """, (nama_petugas, username, password, telepon_clean, 
                  email or None, alamat or None, jabatan, status, id_petugas))
        else:
            # Update tanpa mengubah password
            cur.execute("""
                UPDATE petugas SET
                    nama_petugas = %s,
                    username = %s,
                    telepon = %s,
                    email = %s,
                    alamat = %s,
                    jabatan = %s,
                    status = %s,
                    diperbarui_pada = NOW()
                WHERE id_petugas = %s
            """, (nama_petugas, username, telepon_clean, 
                  email or None, alamat or None, jabatan, status, id_petugas))
        
        conn.commit()
        cur.close()
        conn.close()
        
        return jsonify({
            "error": False,
            "message": "✅ Petugas berhasil diupdate!",
            "telepon": telepon_clean
        })
        
    except Exception as e:
        tb = traceback.format_exc()
        print(tb)
        return jsonify({"error": True, "message": str(e), "trace": tb}), 500

# ===============================
# ===== API HAPUS PETUGAS =======
# ===============================
@app.route("/api/petugas/<int:id_petugas>", methods=["DELETE"])
@login_required
def api_hapus_petugas(id_petugas):
    """Hapus petugas"""
    try:
        # Tidak boleh menghapus diri sendiri
        if id_petugas == session.get('user_id'):
            return jsonify({
                "error": True, 
                "message": "Anda tidak dapat menghapus akun Anda sendiri!"
            }), 400
        
        conn = get_db()
        cur = conn.cursor(dictionary=True)
        
        # Cek apakah petugas exists
        cur.execute("""
            SELECT nama_petugas, username
            FROM petugas 
            WHERE id_petugas = %s
        """, (id_petugas,))
        
        petugas = cur.fetchone()
        if not petugas:
            cur.close()
            conn.close()
            return jsonify({"error": True, "message": "Petugas tidak ditemukan!"}), 404
        
        # Cek apakah petugas punya transaksi penjualan
        cur.execute("""
            SELECT COUNT(*) as total 
            FROM penjualan 
            WHERE id_petugas = %s
        """, (id_petugas,))
        
        total_penjualan = cur.fetchone()['total']
        
        # Cek apakah petugas punya transaksi pembelian
        cur.execute("""
            SELECT COUNT(*) as total 
            FROM pembelian 
            WHERE id_petugas = %s
        """, (id_petugas,))
        
        total_pembelian = cur.fetchone()['total']
        
        if total_penjualan > 0 or total_pembelian > 0:
            cur.close()
            conn.close()
            return jsonify({
                "error": True, 
                "message": f"Petugas '{petugas['nama_petugas']}' tidak bisa dihapus karena memiliki riwayat transaksi!\n\nPenjualan: {total_penjualan} transaksi\nPembelian: {total_pembelian} transaksi"
            }), 400
        
        # Hapus petugas
        cur.execute("DELETE FROM petugas WHERE id_petugas = %s", (id_petugas,))
        conn.commit()
        cur.close()
        conn.close()
        
        return jsonify({
            "error": False,
            "message": f"✅ Petugas '{petugas['nama_petugas']}' berhasil dihapus!"
        })
        
    except Exception as e:
        tb = traceback.format_exc()
        print(tb)
        return jsonify({"error": True, "message": str(e), "trace": tb}), 500
 
# Tambahkan route-route berikut ke app.py

# ===============================
# ===== HALAMAN LAPORAN =========
# ===============================
@app.route("/laporan/penjualan")
@login_required
def laporan_penjualan():
    return render_template("laporan_penjualan.html", nama_petugas=session.get('nama_petugas'))

@app.route("/laporan/pembelian")
@login_required
def laporan_pembelian():
    return render_template("laporan_pembelian.html", nama_petugas=session.get('nama_petugas'))

# ===============================
# ===== API LAPORAN PENJUALAN ===
# ===============================
@app.route("/api/laporan/penjualan/umum")
@login_required
def api_laporan_penjualan_umum():
    """Get laporan umum penjualan per customer dengan filter tanggal"""
    try:
        tanggal_mulai = request.args.get('tanggal_mulai')
        tanggal_selesai = request.args.get('tanggal_selesai')
        nama_customer = request.args.get('nama_customer', '').strip()
        jenis_pembayaran = request.args.get('jenis_pembayaran', 'all').strip()
        
        conn = get_db()
        cur = conn.cursor(dictionary=True)
        
        # Query dengan JOIN ke tabel customer dengan COLLATE untuk mengatasi collation mismatch
        # Ganti query dalam API:
        # Ganti query menjadi:
        query = """
            SELECT 
                COALESCE(p.no_anggota, '0000') as no_anggota,
                CASE 
                    WHEN c.nama_customer IS NOT NULL THEN c.nama_customer
                    WHEN p.nama_pembeli IS NOT NULL AND p.nama_pembeli != '' THEN p.nama_pembeli
                    ELSE 'Customer Umum'
                END as customer,
                COALESCE(c.telepon, '-') as telepon,
                COALESCE(p.metode_pembayaran, 'Tunai') as jenis_pembayaran,
                COUNT(DISTINCT p.id_penjualan) as jumlah_transaksi,
                COALESCE(SUM(detail_item.total_item), 0) as total_item,
                COALESCE(SUM(p.total_harga), 0) as total,
                COALESCE(SUM(detail_promo.total_diskon), 0) as total_promo,
                COALESCE(SUM(
                    CASE 
                        WHEN p.vouchers IS NOT NULL AND p.vouchers != '' 
                        THEN CAST(REPLACE(REPLACE(REPLACE(REPLACE(REPLACE(LOWER(p.vouchers), 'rp', ''), 'voucher', ''), '.', ''), ',', ''), ' ', '') AS UNSIGNED)
                        ELSE 0 
                    END
                ), 0) as total_voucher,
                COALESCE(SUM(
                    CASE 
                        WHEN p.metode_pembayaran = 'Kredit' 
                        THEN (p.total_harga - COALESCE((
                            SELECT SUM(jumlah_bayar) FROM riwayat_pembayaran_kredit 
                            WHERE id_penjualan = p.id_penjualan
                        ), 0))
                        ELSE 0 
                    END
                ), 0) as sisa_hutang,
                COALESCE(MAX(CASE WHEN p.metode_pembayaran = 'Kredit' THEN pk.lama_angsuran END), 0) as lama_angsuran,
                COALESCE(SUM(CASE WHEN p.metode_pembayaran = 'Kredit' THEN pk.bunga_kredit ELSE 0 END), 0) as total_bunga
            FROM penjualan p
            LEFT JOIN customer c ON p.no_anggota COLLATE utf8mb4_unicode_ci = c.no_anggota COLLATE utf8mb4_unicode_ci
            LEFT JOIN (
                SELECT id_penjualan, SUM(diskon) as total_diskon
                FROM detail_penjualan
                GROUP BY id_penjualan
            ) detail_promo ON p.id_penjualan = detail_promo.id_penjualan
            LEFT JOIN (
                SELECT id_penjualan, SUM(jumlah) as total_item
                FROM detail_penjualan
                GROUP BY id_penjualan
            ) detail_item ON p.id_penjualan = detail_item.id_penjualan
            LEFT JOIN pembayaran_kredit pk ON p.id_penjualan = pk.id_penjualan
            WHERE 1=1
        """
        
        params = []
        
        # Filter berdasarkan nama customer
        if nama_customer:
            if nama_customer.lower() == 'customer umum':
                query += " AND (p.no_anggota IS NULL OR p.no_anggota = '' OR p.no_anggota = '0000')"
            else:
                query += " AND (c.nama_customer LIKE %s OR p.no_anggota LIKE %s OR p.nama_pembeli LIKE %s)"
                search_pattern = f"%{nama_customer}%"
                params.extend([search_pattern, search_pattern, search_pattern])
        
        # Filter jenis pembayaran
        if jenis_pembayaran and jenis_pembayaran != 'all':
            query += " AND p.metode_pembayaran = %s"
            params.append(jenis_pembayaran)
        
        # Filter tanggal
        if tanggal_mulai:
            query += " AND p.tanggal >= %s"
            params.append(f"{tanggal_mulai} 00:00:00")
        
        if tanggal_selesai:
            query += " AND p.tanggal <= %s"
            params.append(f"{tanggal_selesai} 23:59:59")
        
        query += """
            GROUP BY 
                CASE 
                    WHEN p.no_anggota IS NOT NULL AND p.no_anggota != '' AND p.no_anggota != '0000' 
                    THEN p.no_anggota 
                    ELSE CONCAT('NONMEMBER_', COALESCE(p.nama_pembeli, 'UMUM'), '_', p.metode_pembayaran)
                END,
                p.no_anggota, 
                c.nama_customer, 
                c.telepon, 
                p.metode_pembayaran,
                p.nama_pembeli
            HAVING total > 0
            ORDER BY total DESC
        """
        
        cur.execute(query, params)
        data = cur.fetchall()
        
        # Calculate totals
        total_keseluruhan = sum(row['total'] for row in data if row['total']) if data else 0
        total_transaksi = sum(row['jumlah_transaksi'] for row in data) if data else 0
        total_promo = sum(row['total_promo'] for row in data) if data else 0
        total_item = sum(row['total_item'] for row in data) if data else 0
        
        # Calculate totals by payment method
        total_kredit = 0
        total_non_kredit = 0
        total_sisa_hutang = 0
        
        for row in data:
            if row.get('jenis_pembayaran', '').lower() == 'kredit':
                total_kredit += int(row['total'] or 0)
                total_sisa_hutang += int(row['sisa_hutang'] or 0)
            else:
                total_non_kredit += int(row['total'] or 0)
        
        # Format data
        for row in data:
            row['total'] = int(row['total'] or 0)
            row['total_promo'] = int(row['total_promo'] or 0)
            row['sisa_hutang'] = int(row['sisa_hutang'] or 0)
            row['jumlah_transaksi'] = int(row['jumlah_transaksi'] or 0)
            row['total_item'] = int(row['total_item'] or 0)
            
            # Tambahan data kredit
            row['lama_angsuran'] = int(row.get('lama_angsuran', 0) or 0)
            row['total_bunga'] = int(row.get('total_bunga', 0) or 0)
            
            # Proses status lunas - berdasarkan sisa_hutang bukan field pembayaran_kredit
            if row.get('jenis_pembayaran', '').lower() == 'kredit':
                # Jika sisa_hutang <= 0, berarti lunas
                if row.get('sisa_hutang', 0) <= 0:
                    row['status_lunas'] = 'Lunas'
                else:
                    row['status_lunas'] = 'Belum Lunas'
            else:
                row['status_lunas'] = '-'
            
            # Hapus field temporary
            if 'status_lunas_list' in row:
                del row['status_lunas_list']
        
        cur.close()
        conn.close()
        
        # Calculate total voucher
        total_voucher = sum(row['total_voucher'] for row in data) if data else 0
        
        # Hitung transaksi yang menggunakan voucher - langsung dari data yang sudah di-GROUP BY
        # Hitung berapa banyak row yang memiliki total_voucher > 0
        count_transaksi_voucher = 0
        if data:
            for row in data:
                if row.get('total_voucher', 0) > 0:
                    count_transaksi_voucher += 1
        
        return jsonify({
            "error": False,
            "data": data,
            "summary": {
                "total_keseluruhan": int(total_keseluruhan),
                "total_promo": int(total_promo),
                "total_voucher": int(total_voucher),
                "total_transaksi": int(total_transaksi),
                "total_item": int(total_item),
                "jumlah_customer": len(data),
                "total_kredit": int(total_kredit),
                "total_non_kredit": int(total_non_kredit),
                "total_sisa_hutang": int(total_sisa_hutang),
                "total_transaksi_voucher": int(count_transaksi_voucher)
            }
        })
        
    except Exception as e:
        tb = traceback.format_exc()
        print("❌ ERROR LAPORAN PENJUALAN UMUM:")
        print(tb)
        return jsonify({"error": True, "message": str(e), "trace": tb}), 500

@app.route("/api/laporan/penjualan/detail")
@login_required
def api_laporan_penjualan_detail():
    """Get laporan detail penjualan per customer dengan daftar barang berdasarkan no_anggota"""
    try:
        no_anggota = request.args.get('no_anggota')
        nama_customer = request.args.get('nama_customer', '').strip()
        tanggal_mulai = request.args.get('tanggal_mulai')
        tanggal_selesai = request.args.get('tanggal_selesai')
        jenis_pembayaran = request.args.get('jenis_pembayaran', 'all').strip()

        # Prioritas: gunakan nama_customer jika ada, jika tidak gunakan no_anggota
        search_by = nama_customer if nama_customer else no_anggota

        if not search_by:
            return jsonify({"error": True, "message": "Parameter pencarian tidak ditemukan"}), 400

        conn = get_db()
        cur = conn.cursor(dictionary=True)

        query = """
            SELECT 
                p.id_penjualan,
                p.faktur,
                p.tanggal,
                p.total_harga,
                COALESCE(p.no_anggota, '0000') as no_anggota,
                CASE 
                    WHEN c.nama_customer IS NOT NULL THEN c.nama_customer
                    WHEN p.nama_pembeli IS NOT NULL AND p.nama_pembeli != '' THEN p.nama_pembeli
                    ELSE 'Customer Umum'
                END as customer,
                COALESCE(c.telepon, '-') as telepon,
                COALESCE(p.metode_pembayaran, 'Tunai') as jenis_pembayaran,
                COALESCE(dp.kode_barang, '-') as kode_barang,
                COALESCE(b.nama_barang, 'Barang Tidak Ditemukan') as nama_barang,
                dp.jumlah as item,
                dp.diskon as promo,
                COALESCE(
                    CASE 
                        WHEN p.vouchers IS NOT NULL AND p.vouchers != '' 
                        THEN CAST(REPLACE(REPLACE(REPLACE(REPLACE(REPLACE(LOWER(p.vouchers), 'rp', ''), 'voucher', ''), '.', ''), ',', ''), ' ', '') AS UNSIGNED)
                        ELSE 0 
                    END, 0
                ) as voucher_transaksi,
                0 as voucher,
                dp.harga_jual as harga,
                dp.subtotal as subtotal_sebelum_diskon,
                dp.total as subtotal,
                COALESCE(
                    (SELECT SUM(jumlah_bayar) FROM riwayat_pembayaran_kredit 
                     WHERE id_penjualan = p.id_penjualan), 0
                ) as total_pembayaran,
                CASE 
                    WHEN p.metode_pembayaran = 'Kredit' 
                    THEN (p.total_harga - COALESCE((
                        SELECT SUM(jumlah_bayar) FROM riwayat_pembayaran_kredit 
                        WHERE id_penjualan = p.id_penjualan
                    ), 0))
                    ELSE 0 
                END as sisa_hutang,
                COALESCE(pk.lama_angsuran, 0) as lama_angsuran,
                COALESCE(pk.bunga_kredit, 0) as bunga_kredit,
                COALESCE(pk.status_lunas, '-') as status_lunas
            FROM penjualan p
            LEFT JOIN customer c ON p.no_anggota COLLATE utf8mb4_unicode_ci = c.no_anggota COLLATE utf8mb4_unicode_ci
            LEFT JOIN detail_penjualan dp ON p.id_penjualan = dp.id_penjualan
            LEFT JOIN barang b ON dp.kode_barang = b.kode_barang
            LEFT JOIN pembayaran_kredit pk ON p.id_penjualan = pk.id_penjualan
            WHERE 1=1
        """

        params = []

        # Filter berdasarkan nama_customer atau no_anggota
        if nama_customer:
            if nama_customer.lower() == 'customer umum':
                query += " AND (p.no_anggota IS NULL OR p.no_anggota = '' OR p.no_anggota = '0000')"
            else:
                query += " AND (c.nama_customer LIKE %s OR p.no_anggota = %s OR p.nama_pembeli LIKE %s)"
                params.extend([f"%{nama_customer}%", nama_customer, f"%{nama_customer}%"])
        elif no_anggota:
            if no_anggota == '0000':
                query += " AND (p.no_anggota IS NULL OR p.no_anggota = '' OR p.no_anggota = '0000')"
            else:
                query += " AND p.no_anggota = %s"
                params.append(no_anggota)

        # Filter tanggal
        if tanggal_mulai:
            query += " AND p.tanggal >= %s"
            params.append(f"{tanggal_mulai} 00:00:00")
        if tanggal_selesai:
            query += " AND p.tanggal <= %s"
            params.append(f"{tanggal_selesai} 23:59:59")

        # Filter jenis pembayaran pada detail laporan penjualan
        if jenis_pembayaran and jenis_pembayaran != 'all':
            query += " AND p.metode_pembayaran = %s"
            params.append(jenis_pembayaran)

        query += " ORDER BY p.tanggal DESC, p.faktur ASC"

        cur.execute(query, params)
        data = cur.fetchall()

        total_keseluruhan = 0
        total_promo = 0
        total_voucher = 0
        total_transaksi = 0
        total_kredit = 0
        total_non_kredit = 0
        customer_name = nama_customer if nama_customer else 'Customer Umum'
        no_anggota_found = '0000'

        # Hitung jumlah transaksi unik dan total voucher per transaksi
        faktur_set = set()
        voucher_per_faktur = {}
        
        # Step 1: Hitung total belanja per faktur untuk perhitungan proporsional
        total_per_faktur = {}
        for row in data:
            faktur = row['faktur']
            if faktur and faktur not in total_per_faktur:
                total_per_faktur[faktur] = 0
            if faktur:
                # Total belanja adalah subtotal_sebelum_diskon (sebelum dikurangi promo)
                total_per_faktur[faktur] += int(row.get('subtotal_sebelum_diskon', 0) or 0)
                # Simpan voucher per faktur
                if faktur not in voucher_per_faktur:
                    voucher_per_faktur[faktur] = int(row.get('voucher_transaksi', 0) or 0)
        
        # Step 2: Proses data dan hitung potongan voucher proporsional per item
        for row in data:
            # TAMBAHKAN FIELD BARANG UNTUK FRONTEND
            row['barang'] = row.get('nama_barang', 'Barang Tidak Ditemukan')
            
            # Konversi nilai numerik
            row['subtotal'] = int(row.get('subtotal', 0) or 0)
            row['subtotal_sebelum_diskon'] = int(row.get('subtotal_sebelum_diskon', 0) or 0)
            row['promo'] = int(row.get('promo', 0) or 0)
            row['item'] = int(row.get('item', 0) or 0)
            row['harga'] = int(row.get('harga', 0) or 0)
            row['total_pembayaran'] = int(row.get('total_pembayaran', 0) or 0)
            row['sisa_hutang'] = int(row.get('sisa_hutang', 0) or 0)
            
            # Tambahan data kredit
            row['lama_angsuran'] = int(row.get('lama_angsuran', 0) or 0)
            row['bunga_kredit'] = int(row.get('bunga_kredit', 0) or 0)
            
            # Proses status lunas untuk kredit - berdasarkan sisa_hutang
            if row.get('jenis_pembayaran', '').lower() == 'kredit':
                if row.get('sisa_hutang', 0) <= 0:
                    row['status_lunas'] = 'Lunas'
                else:
                    row['status_lunas'] = 'Belum Lunas'
            else:
                row['status_lunas'] = '-'
            
            # Format tanggal
            row['tanggal'] = row['tanggal'].strftime('%Y-%m-%d %H:%M:%S') if row['tanggal'] else '-'
            
            # Hitung potongan voucher proporsional per item
            # Rumus: (Harga item / Total belanja) × Nilai voucher
            faktur = row['faktur']
            if faktur and faktur in voucher_per_faktur and faktur in total_per_faktur:
                nilai_voucher = voucher_per_faktur[faktur]
                total_belanja = total_per_faktur[faktur]
                harga_item = row['subtotal_sebelum_diskon']
                
                if total_belanja > 0 and nilai_voucher > 0:
                    potongan_voucher = int((harga_item / total_belanja) * nilai_voucher)
                    row['voucher'] = potongan_voucher
                else:
                    row['voucher'] = 0
            else:
                row['voucher'] = 0
            
            # Hitung total
            total_keseluruhan += row['subtotal']
            total_promo += row['promo']
            total_voucher += row['voucher']
            
            # Hitung total by payment method
            if row.get('jenis_pembayaran', '').lower() == 'kredit':
                total_kredit += row['subtotal']
            else:
                total_non_kredit += row['subtotal']
            
            # Hitung transaksi unik
            if faktur:
                faktur_set.add(faktur)
            
            # Set customer name dari row pertama
            if row['customer'] and row['customer'] != 'Customer Umum':
                customer_name = row['customer']
                no_anggota_found = row['no_anggota']

        total_transaksi = len(faktur_set)

        cur.close()
        conn.close()

        return jsonify({
            "error": False,
            "data": data,
            "no_anggota": no_anggota_found,
            "customer": customer_name,
            "summary": {
                "total_keseluruhan": int(total_keseluruhan),
                "total_promo": int(total_promo),
                "total_voucher": int(total_voucher),
                "total_transaksi": total_transaksi,
                "jumlah_item": len(data),
                "total_kredit": int(total_kredit),
                "total_non_kredit": int(total_non_kredit)
            }
        })

    except Exception as e:
        tb = traceback.format_exc()
        print("❌ ERROR LAPORAN PENJUALAN DETAIL:")
        print(tb)
        return jsonify({"error": True, "message": str(e), "trace": tb}), 500


# ==========================================
# ===== API TAMBAHAN: SEARCH CUSTOMER ===
# ==========================================
@app.route("/api/laporan/penjualan/search-customer")
@login_required
def api_search_customer():
    """Search customer berdasarkan no_anggota atau nama"""
    try:
        search = request.args.get('q', '').strip()
        
        conn = get_db()
        cur = conn.cursor(dictionary=True)
        
        query = """
            SELECT DISTINCT
                COALESCE(p.no_anggota, '0000') as no_anggota,
                CASE 
                    WHEN c.nama_customer IS NOT NULL THEN c.nama_customer
                    WHEN p.nama_pembeli IS NOT NULL AND p.nama_pembeli != '' THEN p.nama_pembeli
                    ELSE 'Customer Umum'
                END as customer,
                COALESCE(c.telepon, '-') as telepon,
                COUNT(DISTINCT p.id_penjualan) as jumlah_transaksi
            FROM penjualan p
            LEFT JOIN customer c ON p.no_anggota COLLATE utf8mb4_unicode_ci = c.no_anggota COLLATE utf8mb4_unicode_ci
            WHERE 1=1
        """
        
        params = []
        
        if search:
            query += " AND (c.nama_customer LIKE %s OR p.no_anggota LIKE %s OR p.nama_pembeli LIKE %s)"
            search_pattern = f"%{search}%"
            params.extend([search_pattern, search_pattern, search_pattern])
        
        query += """
            GROUP BY p.no_anggota, c.nama_customer, c.telepon, p.nama_pembeli
            ORDER BY jumlah_transaksi DESC
            LIMIT 50
        """
        
        cur.execute(query, params)
        data = cur.fetchall()
        
        # Format data
        for row in data:
            row['jumlah_transaksi'] = int(row['jumlah_transaksi'] or 0)
        
        cur.close()
        conn.close()
        
        return jsonify({
            "error": False,
            "data": data
        })
        
    except Exception as e:
        tb = traceback.format_exc()
        print("❌ ERROR SEARCH CUSTOMER:")
        print(tb)
        return jsonify({"error": True, "message": str(e), "trace": tb}), 500

# ===============================
# ===== API LAPORAN PEMBELIAN ===
# ===============================
@app.route("/api/laporan/pembelian/umum")
@login_required
def api_laporan_pembelian_umum():
    """Get laporan umum pembelian per supplier dengan filter tanggal"""
    try:
        tanggal_mulai = request.args.get('tanggal_mulai')
        tanggal_selesai = request.args.get('tanggal_selesai')
        
        conn = get_db()
        cur = conn.cursor(dictionary=True)
        
        query = """
    SELECT 
        COALESCE(s.nama_supplier, 'Supplier Umum') as anggota,
        COALESCE(s.nama_kontak, '-') as kontak,
        p.id_supplier,
        COUNT(DISTINCT p.id_pembelian) as jumlah_transaksi,
        SUM(p.total_bayar) as total  -- GUNAKAN total_bayer DARI TABEL pembelian
    FROM pembelian p
    LEFT JOIN supplier s ON p.id_supplier = s.id_supplier
    WHERE 1=1
"""
        
        params = []
        
        # PERBAIKAN: Filter tanggal dengan >= dan <=
        if tanggal_mulai:
            query += " AND p.tanggal >= %s"
            params.append(f"{tanggal_mulai} 00:00:00")
        
        if tanggal_selesai:
            query += " AND p.tanggal <= %s"
            params.append(f"{tanggal_selesai} 23:59:59")
        
        query += """
    GROUP BY p.id_supplier, s.nama_supplier, s.nama_kontak
    HAVING total > 0
    ORDER BY total DESC
"""
        
        cur.execute(query, params)
        data = cur.fetchall()
        
        # Calculate totals
        total_keseluruhan = sum(row['total'] for row in data if row['total']) if data else 0
        total_transaksi = sum(row['jumlah_transaksi'] for row in data) if data else 0
        
        # Format data
        for row in data:
            row['total'] = int(row['total'] or 0)
            row['jumlah_transaksi'] = int(row['jumlah_transaksi'] or 0)
            row['anggota'] = row['anggota'] if row['anggota'] else 'Supplier Umum'
            row['kontak'] = row['kontak'] if row['kontak'] else '-'
        
        cur.close()
        conn.close()
        
        return jsonify({
            "error": False,
            "data": data,
            "summary": {
                "total_keseluruhan": int(total_keseluruhan),
                "total_transaksi": int(total_transaksi),
                "jumlah_supplier": len(data)
            }
        })
        
    except Exception as e:
        tb = traceback.format_exc()
        print(tb)
        return jsonify({"error": True, "message": str(e), "trace": tb}), 500

@app.route("/api/laporan/pembelian/detail")
@login_required
def api_laporan_pembelian_detail():
    """Get laporan detail pembelian per supplier dengan daftar barang"""
    try:
        # Terima parameter dari frontend
        nama_supplier = request.args.get('nama_supplier')  # Ubah dari 'anggota' ke 'nama_supplier'
        id_supplier_param = request.args.get('id_supplier')
        tanggal_mulai = request.args.get('tanggal_mulai')
        tanggal_selesai = request.args.get('tanggal_selesai')
        
        conn = get_db()
        cur = conn.cursor(dictionary=True)
        
        # ✅ PERBAIKAN: Handle case untuk semua supplier atau supplier spesifik
        if not nama_supplier or nama_supplier == '':
            # Query untuk SEMUA pembelian dari semua supplier
            query = """
                SELECT 
                    p.id_pembelian,
                    p.tanggal,
                    COALESCE(s.nama_supplier, 'Supplier Umum') as anggota,
                    COALESCE(s.nama_kontak, '-') as kontak,
                    b.kode_barang as faktur,
                    b.nama_barang as barang,
                    dpb.jumlah as item,
                    dpb.harga_beli as harga_satuan,
                    dpb.harga_beli * dpb.jumlah as subtotal
                FROM pembelian p
                JOIN detail_pembelian dpb ON p.id_pembelian = dpb.id_pembelian
                JOIN detail_barang db ON dpb.id_detail = db.id_detail
                JOIN barang b ON db.id_barang = b.id_barang
                LEFT JOIN supplier s ON p.id_supplier = s.id_supplier
                WHERE 1=1
            """
            params = []
        elif id_supplier_param == 'null' or nama_supplier == 'Supplier Umum':
            # Query untuk supplier umum (p.id_supplier IS NULL)
            query = """
                SELECT 
                    p.id_pembelian,
                    p.tanggal,
                    'Supplier Umum' as anggota,
                    '-' as kontak,
                    b.kode_barang as faktur,
                    b.nama_barang as barang,
                    dpb.jumlah as item,
                    dpb.harga_beli as harga_satuan,
                    dpb.harga_beli * dpb.jumlah as subtotal
                FROM pembelian p
                JOIN detail_pembelian dpb ON p.id_pembelian = dpb.id_pembelian
                JOIN detail_barang db ON dpb.id_detail = db.id_detail
                JOIN barang b ON db.id_barang = b.id_barang
                WHERE p.id_supplier IS NULL
            """
            params = []
        else:
            # Query untuk supplier normal - AMBIL DARI p.id_supplier
            query = """
                SELECT 
                    p.id_pembelian,
                    p.tanggal,
                    s.nama_supplier as anggota,
                    COALESCE(s.nama_kontak, '-') as kontak,
                    b.kode_barang as faktur,
                    b.nama_barang as barang,
                    dpb.jumlah as item,
                    dpb.harga_beli as harga_satuan,
                    dpb.harga_beli * dpb.jumlah as subtotal
                FROM pembelian p
                JOIN detail_pembelian dpb ON p.id_pembelian = dpb.id_pembelian
                JOIN detail_barang db ON dpb.id_detail = db.id_detail
                JOIN barang b ON db.id_barang = b.id_barang
                JOIN supplier s ON p.id_supplier = s.id_supplier
                WHERE s.nama_supplier = %s
            """
            params = [nama_supplier]
        # Filter tanggal
        if tanggal_mulai:
            query += " AND p.tanggal >= %s"
            params.append(f"{tanggal_mulai} 00:00:00")

        if tanggal_selesai:
            query += " AND p.tanggal <= %s"
            params.append(f"{tanggal_selesai} 23:59:59")
        
        query += " ORDER BY p.tanggal DESC, b.nama_barang ASC"
        
        cur.execute(query, params)
        data = cur.fetchall()
        
        # Calculate totals
        total_keseluruhan = 0
        total_item = 0
        
        # Format data
        for row in data:
            row['subtotal'] = int(row.get('subtotal', 0) or 0)
            row['item'] = int(row.get('item', 0) or 0)
            row['harga_satuan'] = int(row.get('harga_satuan', 0) or 0)
            row['tanggal'] = row['tanggal'].strftime('%Y-%m-%d %H:%M:%S') if row['tanggal'] else '-'
            
            total_keseluruhan += row['subtotal']
            total_item += row['item']
        
        # ✅ QUERY SUMMARY TERPISAH
        if not nama_supplier or nama_supplier == '':
            # Summary untuk SEMUA pembelian
            summary_query = """
                SELECT 
                    COUNT(DISTINCT p.id_pembelian) as total_transaksi
                FROM pembelian p
                JOIN detail_pembelian dpb ON p.id_pembelian = dpb.id_pembelian
                JOIN detail_barang db ON dpb.id_detail = db.id_detail
                JOIN barang b ON db.id_barang = b.id_barang
                WHERE 1=1
            """
            summary_params = []
        elif id_supplier_param == 'null' or nama_supplier == 'Supplier Umum':
            summary_query = """
                SELECT 
                    COUNT(DISTINCT p.id_pembelian) as total_transaksi
                FROM pembelian p
                JOIN detail_pembelian dpb ON p.id_pembelian = dpb.id_pembelian
                JOIN detail_barang db ON dpb.id_detail = db.id_detail
                JOIN barang b ON db.id_barang = b.id_barang
                WHERE p.id_supplier IS NULL
            """
            summary_params = []
        else:
            summary_query = """
                SELECT 
                    COUNT(DISTINCT p.id_pembelian) as total_transaksi
                FROM pembelian p
                JOIN detail_pembelian dpb ON p.id_pembelian = dpb.id_pembelian
                JOIN detail_barang db ON dpb.id_detail = db.id_detail
                JOIN barang b ON db.id_barang = b.id_barang
                JOIN supplier s ON p.id_supplier = s.id_supplier
                WHERE s.nama_supplier = %s
            """
            summary_params = [nama_supplier]
        
        if tanggal_mulai:
            summary_query += " AND DATE(p.tanggal) >= %s"
            summary_params.append(tanggal_mulai)
        
        if tanggal_selesai:
            summary_query += " AND DATE(p.tanggal) <= %s"
            summary_params.append(tanggal_selesai)
        
        cur.execute(summary_query, summary_params)
        summary_result = cur.fetchone()
        
        cur.close()
        conn.close()
        
        return jsonify({
            "error": False,
            "data": data,
            "anggota": nama_supplier if nama_supplier else "Semua Supplier",
            "summary": {
                "total_keseluruhan": int(total_keseluruhan),
                "total_item": int(total_item),
                "total_transaksi": int(summary_result['total_transaksi'] or 0),
                "jumlah_record": len(data)
            }
        })
        
    except Exception as e:
        tb = traceback.format_exc()
        print("❌ ERROR LAPORAN PEMBELIAN DETAIL:")
        print(tb)
        return jsonify({"error": True, "message": str(e), "trace": tb}), 500
        
@app.route("/struk/view/<int:id_faktur>")
@login_required
def lihat_struk(id_faktur):
    """Tampilkan struk thermal 58mm untuk auto-print"""
    
    try:
        conn = get_db()  # Gunakan get_db() yang sudah ada
        cur = conn.cursor(dictionary=True)
        
        # Coba cari di faktur_penjualan dulu
        cur.execute("""
            SELECT 
                fp.*,
                'penjualan' as tipe,
                fp.id_penjualan as ref_id,
                fp.nama_customer as pelanggan,
                fp.grand_total as total,
                fp.html_content as html
            FROM faktur_penjualan fp
            WHERE fp.id_faktur_penjualan = %s
        """, (id_faktur,))
        
        row = cur.fetchone()
        
        # Jika tidak ditemukan di penjualan, cari di pembelian
        if not row:
            cur.execute("""
                SELECT 
                    fb.*,
                    'pembelian' as tipe,
                    fb.id_pembelian as ref_id,
                    fb.nama_supplier as pelanggan,
                    fb.grand_total as total,
                    fb.html_content as html
                FROM faktur_pembelian fb
                WHERE fb.id_faktur_pembelian = %s
            """, (id_faktur,))
            row = cur.fetchone()
        
        if not row:
            cur.close()
            conn.close()
            return "Faktur tidak ditemukan", 404
        
        # Ambil detail items dari HTML atau query ulang
        if row.get("html"):
            # Parse items dari data transaksi asli
            if row['tipe'] == 'penjualan':
                cur.execute("""
                    SELECT 
                        b.kode_barang as kode,
                        b.nama_barang as nama,
                        dp.jumlah as jumlah,  # PASTIKAN nama field adalah 'jumlah'
                        dp.harga_jual as harga,
                        dp.total as subtotal
                    FROM detail_penjualan dp
                    JOIN detail_barang db ON dp.id_detail = db.id_detail
                    JOIN barang b ON db.id_barang = b.id_barang
                    JOIN penjualan p ON dp.id_penjualan = p.id_penjualan
                    WHERE p.id_penjualan = %s
                    ORDER BY b.nama_barang
                """, (row['ref_id'],))
            else:
                cur.execute("""
                    SELECT 
                        b.kode_barang as kode,
                        b.nama_barang as nama,
                        dpb.jumlah as jumlah,  # PASTIKAN nama field adalah 'jumlah'
                        dpb.harga_beli as harga,
                        (dpb.jumlah * dpb.harga_beli) as subtotal
                    FROM detail_pembelian dpb
                    JOIN detail_barang db ON dpb.id_detail = db.id_detail
                    JOIN barang b ON db.id_barang = b.id_barang
                    WHERE dpb.id_pembelian = %s
                    ORDER BY b.nama_barang
                """, (row['ref_id'],))
            
            items = cur.fetchall()
            
            # **PERBAIKAN DI SINI: Pastikan jumlah adalah integer**
            total_item_global = 0
            for item in items:
                # Konversi jumlah ke integer
                if 'jumlah' in item:
                    try:
                        item['jumlah'] = int(float(item['jumlah']))
                    except (ValueError, TypeError):
                        item['jumlah'] = 0
                else:
                    item['jumlah'] = 0
                
                # Hitung total item global
                total_item_global += item['jumlah']
                
                # Pastikan subtotal adalah integer
                if 'subtotal' in item:
                    try:
                        item['subtotal'] = int(float(item['subtotal']))
                    except (ValueError, TypeError):
                        # Jika subtotal tidak ada, hitung dari jumlah * harga
                        if 'harga' in item and 'jumlah' in item:
                            try:
                                item['subtotal'] = int(float(item['harga'])) * item['jumlah']
                            except (ValueError, TypeError):
                                item['subtotal'] = 0
            
            # Format tanggal
            tanggal_str = row['tanggal_faktur'].strftime("%d/%m/%Y %H:%M:%S") if isinstance(row.get('tanggal_faktur'), datetime) else str(row.get('tanggal_faktur', '-'))
            
            # Ambil nomor_faktur
            nomor_faktur = row.get('faktur', '-')
            
            # Render struk 58mm dengan meneruskan total_item_global
            return render_template("struk_58mm.html",
                                 tipe=row['tipe'],
                                 nomor_faktur=nomor_faktur,
                                 tanggal=tanggal_str,
                                 kepada=row.get('pelanggan', '-'),
                                 items=items,
                                 total=int(row.get('total', 0)),
                                 total_pajak=0,
                                 biaya_kirim=0,
                                 dibayar=int(row.get('total', 0)),
                                 saldo=0,
                                 metode_pembayaran=row.get('metode_pembayaran', 'Tunai'),  # PERBAIKAN: kirim metode pembayaran
                                 terbilang=angka_ke_terbilang(row.get('total', 0)).capitalize() + " Rupiah",
                                 nama_petugas=session.get('nama_petugas'),
                                 auto_print=True,
                                 interest_percent=None,
                                 total_item_global=total_item_global)  # Tambahkan parameter ini
        
        return "Data faktur tidak lengkap", 404
        
    except Exception as e:
        return f"Error: {str(e)}", 500
    finally:
        if 'cur' in locals():
            cur.close()
        if 'conn' in locals():
            conn.close()
# ===============================
# ===== API LAPORAN PENJUALAN A4 (DIPERBAIKI) ===
# ===============================

@app.route("/laporan/penjualan-a4")
@login_required
def laporan_penjualan_a4():
    """Halaman laporan penjualan A4 - format umum (aggregate per customer)"""
    tanggal_mulai = request.args.get('tanggal_mulai')
    tanggal_selesai = request.args.get('tanggal_selesai')
    nama_customer = request.args.get('nama_customer')
    nama_petugas = session.get('username', 'Admin')  # Ambil dari session

    return render_template(
        'laporan_penjualan_a4.html',
        tanggal_mulai=tanggal_mulai,
        tanggal_selesai=tanggal_selesai,
        nama_customer=nama_customer,
        nama_petugas=nama_petugas,
        now=datetime.now
    )


@app.route("/api/laporan/penjualan-a4/data")
@login_required
def laporan_penjualan_a4_data():
    """API untuk data laporan penjualan A4 - AGGREGATE PER CUSTOMER (mirip laporan umum)"""
    try:
        tanggal_mulai = request.args.get('tanggal_mulai')
        tanggal_selesai = request.args.get('tanggal_selesai')
        nama_customer = request.args.get('nama_customer', '').strip()

        conn = get_db()
        cur = conn.cursor(dictionary=True)

        # ✅ QUERY SAMA DENGAN LAPORAN UMUM - gunakan no_anggota dan JOIN ke customer
        query = """
            SELECT 
                COALESCE(p.no_anggota, '0000') as no_anggota,
                CASE 
                    WHEN c.nama_customer IS NOT NULL THEN c.nama_customer
                    WHEN p.nama_pembeli IS NOT NULL AND p.nama_pembeli != '' THEN p.nama_pembeli
                    ELSE 'Customer Umum'
                END as customer,
                COALESCE(c.telepon, '-') as telepon,
                COUNT(DISTINCT p.id_penjualan) as jumlah_transaksi,
                COALESCE(SUM(p.total_harga), 0) as total,
                COALESCE(SUM(dp.diskon), 0) as total_promo,
                COALESCE(SUM(
                    CASE 
                        WHEN p.vouchers IS NOT NULL AND p.vouchers != '' 
                        THEN CAST(REPLACE(REPLACE(REPLACE(REPLACE(REPLACE(LOWER(p.vouchers), 'rp', ''), 'voucher', ''), '.', ''), ',', ''), ' ', '') AS UNSIGNED)
                        ELSE 0 
                    END
                ), 0) as total_voucher,
                COALESCE(MAX(CASE WHEN p.metode_pembayaran = 'Kredit' THEN pk.lama_angsuran END), 0) as lama_angsuran,
                COALESCE(SUM(CASE WHEN p.metode_pembayaran = 'Kredit' THEN pk.bunga_kredit ELSE 0 END), 0) as total_bunga,
                COALESCE(SUM(
                    CASE 
                        WHEN p.metode_pembayaran = 'Kredit' 
                        THEN (p.total_harga - COALESCE((
                            SELECT SUM(jumlah_bayar) FROM riwayat_pembayaran_kredit 
                            WHERE id_penjualan = p.id_penjualan
                        ), 0))
                        ELSE 0 
                    END
                ), 0) as total_sisa_hutang
            FROM penjualan p
            LEFT JOIN customer c ON p.no_anggota COLLATE utf8mb4_unicode_ci = c.no_anggota COLLATE utf8mb4_unicode_ci
            LEFT JOIN detail_penjualan dp ON p.id_penjualan = dp.id_penjualan
            LEFT JOIN pembayaran_kredit pk ON p.id_penjualan = pk.id_penjualan
            WHERE 1=1
        """
        
        params = []
        
        # Filter berdasarkan nama customer (sama seperti laporan umum)
        if nama_customer:
            if nama_customer.lower() == 'customer umum':
                query += " AND (p.no_anggota IS NULL OR p.no_anggota = '' OR p.no_anggota = '0000')"
            else:
                query += " AND (c.nama_customer LIKE %s OR p.no_anggota LIKE %s OR p.nama_pembeli LIKE %s)"
                search_pattern = f"%{nama_customer}%"
                params.extend([search_pattern, search_pattern, search_pattern])
        
        # Filter tanggal
        if tanggal_mulai:
            query += " AND p.tanggal >= %s"
            params.append(f"{tanggal_mulai} 00:00:00")
        
        if tanggal_selesai:
            query += " AND p.tanggal <= %s"
            params.append(f"{tanggal_selesai} 23:59:59")
        
        query += """
            GROUP BY 
                CASE 
                    WHEN p.no_anggota IS NOT NULL AND p.no_anggota != '' AND p.no_anggota != '0000' 
                    THEN p.no_anggota 
                    ELSE CONCAT('NONMEMBER_', COALESCE(p.nama_pembeli, 'UMUM'))
                END,
                p.no_anggota, c.nama_customer, c.telepon, p.nama_pembeli
            HAVING total > 0
            ORDER BY total DESC
        """

        cur.execute(query, params)
        data = cur.fetchall()

        # Calculate totals
        total_keseluruhan = sum(row['total'] for row in data if row['total']) if data else 0
        total_transaksi = sum(row['jumlah_transaksi'] for row in data) if data else 0
        total_promo = sum(row['total_promo'] for row in data) if data else 0
        total_voucher = sum(row['total_voucher'] for row in data) if data else 0
        
        # Format data
        for row in data:
            row['total'] = int(row['total'] or 0)
            row['total_promo'] = int(row['total_promo'] or 0)
            row['total_voucher'] = int(row['total_voucher'] or 0)
            row['jumlah_transaksi'] = int(row['jumlah_transaksi'] or 0)
            row['lama_angsuran'] = int(row.get('lama_angsuran', 0) or 0)
            row['total_bunga'] = int(row.get('total_bunga', 0) or 0)
            row['total_sisa_hutang'] = int(row.get('total_sisa_hutang', 0) or 0)

            # Proses status lunas - berdasarkan total_sisa_hutang
            # Cek apakah ada transaksi kredit dengan sisa hutang
            if row.get('total_sisa_hutang', 0) > 0:
                row['status_lunas'] = 'Belum Lunas'
            else:
                row['status_lunas'] = '-'

        cur.close()
        conn.close()

        return jsonify({
            "error": False,
            "data": data,
            "summary": {
                "total_keseluruhan": int(total_keseluruhan),
                "total_promo": int(total_promo),
                "total_voucher": int(total_voucher),
                "total_transaksi": int(total_transaksi),
                "jumlah_customer": len(data)
            }
        })

    except Exception as e:
        tb = traceback.format_exc()
        print("❌ ERROR in laporan_penjualan_a4_data:")
        print(tb)
        return jsonify({
            "error": True, 
            "message": f"Database error: {str(e)}",
            "trace": tb
        }), 500


# ===============================
# ===== API LAPORAN PENJUALAN DETAIL A4 (DIPERBAIKI) ====
# ===============================
@app.route("/laporan/penjualan-detail-a4")
@login_required
def laporan_penjualan_detail_a4():
    """Halaman laporan penjualan detail A4"""
    tanggal_mulai = request.args.get('tanggal_mulai')
    tanggal_selesai = request.args.get('tanggal_selesai')
    nama_customer = request.args.get('nama_customer')
    no_anggota = request.args.get('no_anggota')
    nama_petugas = session.get('username', 'Admin')

    return render_template(
        'laporan_penjualan_detail_a4.html',
        tanggal_mulai=tanggal_mulai,
        tanggal_selesai=tanggal_selesai,
        nama_customer=nama_customer,
        no_anggota=no_anggota,
        nama_petugas=nama_petugas,
        now=datetime.now
    )


@app.route("/api/laporan/penjualan/detail-a4")
@login_required
def api_laporan_penjualan_detail_a4():
    """Get laporan detail penjualan per customer - SAMA SEPERTI DETAIL BIASA"""
    try:
        no_anggota = request.args.get('no_anggota')
        nama_customer = request.args.get('nama_customer', '').strip()
        tanggal_mulai = request.args.get('tanggal_mulai')
        tanggal_selesai = request.args.get('tanggal_selesai')

        # Prioritas: gunakan nama_customer jika ada, jika tidak gunakan no_anggota
        search_by = nama_customer if nama_customer else no_anggota

        if not search_by:
            return jsonify({"error": True, "message": "Parameter pencarian tidak ditemukan"}), 400

        conn = get_db()
        cur = conn.cursor(dictionary=True)

        # ✅ QUERY SAMA DENGAN LAPORAN DETAIL BIASA
        query = """
            SELECT 
                p.id_penjualan,
                p.faktur,
                p.tanggal,
                COALESCE(p.no_anggota, '0000') as no_anggota,
                CASE 
                    WHEN c.nama_customer IS NOT NULL THEN c.nama_customer
                    WHEN p.nama_pembeli IS NOT NULL AND p.nama_pembeli != '' THEN p.nama_pembeli
                    ELSE 'Customer Umum'
                END as customer,
                COALESCE(c.telepon, '-') as telepon,
                COALESCE(dp.kode_barang, '-') as kode_barang,
                COALESCE(b.nama_barang, 'Barang Tidak Ditemukan') as nama_barang,
                dp.jumlah as item,
                dp.diskon as promo,
                COALESCE(
                    CASE 
                        WHEN p.vouchers IS NOT NULL AND p.vouchers != '' 
                        THEN CAST(REPLACE(REPLACE(REPLACE(REPLACE(REPLACE(LOWER(p.vouchers), 'rp', ''), 'voucher', ''), '.', ''), ',', ''), ' ', '') AS UNSIGNED)
                        ELSE 0 
                    END, 0
                ) as voucher_transaksi,
                0 as voucher,
                dp.harga_jual as harga,
                dp.subtotal as subtotal_sebelum_diskon,
                dp.total as subtotal,
                COALESCE(
                    CASE 
                        WHEN p.metode_pembayaran = 'Kredit' 
                        THEN (p.total_harga - COALESCE((
                            SELECT SUM(jumlah_bayar) FROM riwayat_pembayaran_kredit 
                            WHERE id_penjualan = p.id_penjualan
                        ), 0))
                        ELSE 0 
                    END
                ) as sisa_hutang,
                COALESCE(p.metode_pembayaran, 'Tunai') as metode_pembayaran,
                COALESCE(pk.lama_angsuran, 0) as lama_angsuran,
                COALESCE(pk.bunga_kredit, 0) as bunga_kredit
            FROM penjualan p
            LEFT JOIN customer c ON p.no_anggota COLLATE utf8mb4_unicode_ci = c.no_anggota COLLATE utf8mb4_unicode_ci
            LEFT JOIN detail_penjualan dp ON p.id_penjualan = dp.id_penjualan
            LEFT JOIN barang b ON dp.kode_barang = b.kode_barang
            LEFT JOIN pembayaran_kredit pk ON p.id_penjualan = pk.id_penjualan
            WHERE 1=1
        """

        params = []

        # Filter berdasarkan nama_customer atau no_anggota (sama seperti detail biasa)
        if nama_customer:
            if nama_customer.lower() == 'customer umum':
                query += " AND (p.no_anggota IS NULL OR p.no_anggota = '' OR p.no_anggota = '0000')"
            else:
                query += " AND (c.nama_customer LIKE %s OR p.no_anggota = %s OR p.nama_pembeli LIKE %s)"
                params.extend([f"%{nama_customer}%", nama_customer, f"%{nama_customer}%"])
        elif no_anggota:
            if no_anggota == '0000':
                query += " AND (p.no_anggota IS NULL OR p.no_anggota = '' OR p.no_anggota = '0000')"
            else:
                query += " AND p.no_anggota = %s"
                params.append(no_anggota)

        # Filter tanggal
        if tanggal_mulai:
            query += " AND p.tanggal >= %s"
            params.append(f"{tanggal_mulai} 00:00:00")
        if tanggal_selesai:
            query += " AND p.tanggal <= %s"
            params.append(f"{tanggal_selesai} 23:59:59")

        query += " ORDER BY p.tanggal DESC, p.faktur ASC"

        cur.execute(query, params)
        data = cur.fetchall()

        total_keseluruhan = 0
        total_promo = 0
        total_voucher = 0
        total_transaksi = 0
        customer_name = nama_customer if nama_customer else 'Customer Umum'
        no_anggota_found = '0000'
        telepon = '-'

        # Hitung jumlah transaksi unik dan voucher per transaksi
        faktur_set = set()
        voucher_per_faktur = {}
        
        # Step 1: Hitung total belanja per faktur untuk perhitungan proporsional
        total_per_faktur = {}
        for row in data:
            faktur = row['faktur']
            if faktur and faktur not in total_per_faktur:
                total_per_faktur[faktur] = 0
            if faktur:
                # Total belanja adalah subtotal_sebelum_diskon (sebelum dikurangi promo)
                total_per_faktur[faktur] += int(row.get('subtotal_sebelum_diskon', 0) or 0)
                # Simpan voucher per faktur
                if faktur not in voucher_per_faktur:
                    voucher_per_faktur[faktur] = int(row.get('voucher_transaksi', 0) or 0)
        
        # Step 2: Proses data dan hitung potongan voucher proporsional per item
        for row in data:
            row['subtotal'] = int(row.get('subtotal', 0) or 0)
            row['subtotal_sebelum_diskon'] = int(row.get('subtotal_sebelum_diskon', 0) or 0)
            row['promo'] = int(row.get('promo', 0) or 0)
            row['item'] = int(row.get('item', 0) or 0)
            row['harga'] = int(row.get('harga', 0) or 0)
            row['sisa_hutang'] = int(row.get('sisa_hutang', 0) or 0)
            row['lama_angsuran'] = int(row.get('lama_angsuran', 0) or 0)
            row['bunga_kredit'] = int(row.get('bunga_kredit', 0) or 0)
            row['tanggal'] = row['tanggal'].strftime('%Y-%m-%d %H:%M:%S') if row['tanggal'] else '-'
            
            # Proses status lunas untuk kredit - berdasarkan sisa_hutang
            if row.get('metode_pembayaran', '').lower() == 'kredit':
                if row.get('sisa_hutang', 0) <= 0:
                    row['status_lunas'] = 'Lunas'
                else:
                    row['status_lunas'] = 'Belum Lunas'
            else:
                row['status_lunas'] = '-'
            
            # Hitung potongan voucher proporsional per item
            # Rumus: (Harga item / Total belanja) × Nilai voucher
            faktur = row['faktur']
            if faktur and faktur in voucher_per_faktur and faktur in total_per_faktur:
                nilai_voucher = voucher_per_faktur[faktur]
                total_belanja = total_per_faktur[faktur]
                harga_item = row['subtotal_sebelum_diskon']
                
                if total_belanja > 0 and nilai_voucher > 0:
                    potongan_voucher = int((harga_item / total_belanja) * nilai_voucher)
                    row['voucher'] = potongan_voucher
                else:
                    row['voucher'] = 0
            else:
                row['voucher'] = 0
            
            total_keseluruhan += row['subtotal']
            total_promo += row['promo']
            total_voucher += row['voucher']
            
            # Hitung transaksi unik
            if faktur:
                faktur_set.add(faktur)
            
            # Set customer info dari row pertama
            if row['customer'] and row['customer'] != 'Customer Umum':
                customer_name = row['customer']
                no_anggota_found = row['no_anggota']
                telepon = row['telepon']

        total_transaksi = len(faktur_set)

        cur.close()
        conn.close()

        return jsonify({
            "error": False,
            "data": data,
            "no_anggota": no_anggota_found,
            "customer": customer_name,
            "telepon": telepon,
            "summary": {
                "total_keseluruhan": int(total_keseluruhan),
                "total_promo": int(total_promo),
                "total_voucher": int(total_voucher),
                "total_transaksi": total_transaksi,
                "jumlah_item": len(data)
            }
        })

    except Exception as e:
        tb = traceback.format_exc()
        print("❌ ERROR LAPORAN PENJUALAN DETAIL A4:")
        print(tb)
        return jsonify({"error": True, "message": str(e), "trace": tb}), 500


# ===============================
# ===== HALAMAN LAPORAN PEMBELIAN A4 ====
# ===============================
@app.route("/laporan/pembelian-a4")
@login_required
def laporan_pembelian_a4():
    """Halaman laporan pembelian format A4"""
    # Ambil parameter filter jika ada
    tanggal_mulai = request.args.get('tanggal_mulai')
    tanggal_selesai = request.args.get('tanggal_selesai')
    nama_supplier = request.args.get('nama_supplier')
    nama_petugas = session.get('nama_petugas', 'Admin')

    return render_template(
        'laporan_pembelian_a4.html',
        tanggal_mulai=tanggal_mulai,
        tanggal_selesai=tanggal_selesai,
        nama_supplier=nama_supplier,
        nama_petugas=nama_petugas,
        now=datetime.now
    )

# ===============================
# ===== API LAPORAN PEMBELIAN A4 DATA ====
# ===============================
@app.route("/api/laporan/pembelian-a4/data")
@login_required
def laporan_pembelian_a4_data():
    """API untuk data laporan pembelian A4 - aggregate per supplier"""
    try:
        tanggal_mulai = request.args.get('tanggal_mulai')
        tanggal_selesai = request.args.get('tanggal_selesai')
        nama_supplier = request.args.get('nama_supplier')

        conn = get_db()
        cur = conn.cursor(dictionary=True)

        # ✅ QUERY UNTUK PEMBELIAN - AGGREGATE PER SUPPLIER
        query = """
            SELECT 
                COALESCE(s.nama_supplier, 'Supplier Umum') as supplier,
                COALESCE(s.nama_kontak, '-') as kontak,
                COUNT(DISTINCT p.id_pembelian) as jumlah_transaksi,
                COALESCE(SUM(dp.jumlah * dp.harga_beli), 0) as total
            FROM pembelian p
            LEFT JOIN detail_pembelian dp ON p.id_pembelian = dp.id_pembelian
            LEFT JOIN detail_barang db ON dp.id_detail = db.id_detail
            LEFT JOIN barang b ON db.id_barang = b.id_barang
            LEFT JOIN supplier s ON b.id_supplier = s.id_supplier
            WHERE 1=1
        """
        
        params = []
        
        # Filter tanggal
        if tanggal_mulai:
            query += " AND DATE(p.tanggal) >= %s"
            params.append(tanggal_mulai)
        
        if tanggal_selesai:
            query += " AND DATE(p.tanggal) <= %s"
            params.append(tanggal_selesai)
        
        # Filter supplier
        if nama_supplier and nama_supplier.strip():
            supplier_name = nama_supplier.strip()
            if supplier_name.lower() == 'supplier umum':
                query += " AND (s.nama_supplier IS NULL OR s.nama_supplier = '')"
            else:
                query += " AND s.nama_supplier = %s"
                params.append(supplier_name)

        query += """
            GROUP BY s.nama_supplier, s.nama_kontak
            HAVING total > 0
            ORDER BY total DESC
        """

        cur.execute(query, params)
        data = cur.fetchall()

        # Calculate totals
        total_keseluruhan = 0
        total_transaksi = 0
        
        # Format data untuk response
        suppliers = []
        for row in data:
            supplier_data = {
                "supplier": row["supplier"],
                "kontak": row["kontak"],
                "jumlah_transaksi": int(row["jumlah_transaksi"] or 0),
                "total": int(row["total"] or 0)
            }
            suppliers.append(supplier_data)
            
            # Hitung total keseluruhan
            total_keseluruhan += supplier_data["total"]
            total_transaksi += supplier_data["jumlah_transaksi"]

        cur.close()
        conn.close()

        return jsonify({
            "error": False,
            "suppliers": suppliers,
            "summary": {
                "total_keseluruhan": int(total_keseluruhan),
                "total_transaksi": int(total_transaksi),
                "jumlah_supplier": len(suppliers)
            },
            "filter_supplier": nama_supplier or "Semua Supplier"
        })

    except Exception as e:
        tb = traceback.format_exc()
        print("❌ ERROR in laporan_pembelian_a4_data:")
        print(tb)
        return jsonify({
            "error": True, 
            "message": f"Database error: {str(e)}",
            "trace": tb
        }), 500

# ===============================
# ===== API LAPORAN PEMBELIAN DETAIL A4 (FIXED) ====
# ===============================
# ===============================
# ===== API LAPORAN PEMBELIAN DETAIL A4 (FIXED V2) ====
# ===============================
@app.route("/api/laporan/pembelian/detail-a4")
@login_required
def api_laporan_pembelian_detail_a4():
    """Get laporan detail pembelian per supplier dengan daftar barang - FORMAT A4"""
    try:
        nama_supplier = request.args.get('nama_supplier') or request.args.get('anggota')
        tanggal_mulai = request.args.get('tanggal_mulai')
        tanggal_selesai = request.args.get('tanggal_selesai')

        if not nama_supplier:
            return jsonify({"error": True, "message": "Nama supplier wajib diisi untuk laporan detail"}), 400

        conn = get_db()
        cur = conn.cursor(dictionary=True)

        # PERBAIKAN: Coba beberapa kemungkinan nama kolom faktur
        # Cek dulu kolom apa yang ada
        cur.execute("""
            SELECT 
                COLUMN_NAME,
                DATA_TYPE 
            FROM INFORMATION_SCHEMA.COLUMNS 
            WHERE TABLE_SCHEMA = DATABASE() 
            AND TABLE_NAME = 'pembelian'
            AND COLUMN_NAME LIKE '%faktur%'
        """)
        faktur_columns = cur.fetchall()
        
        faktur_field = "CONCAT('F-', p.id_pembelian)"  # Default jika tidak ada kolom faktur
        
        if faktur_columns:
            # Ambil kolom pertama yang mengandung 'faktur'
            for col in faktur_columns:
                if 'faktur' in col['COLUMN_NAME'].lower():
                    faktur_field = f"COALESCE(p.{col['COLUMN_NAME']}, CONCAT('F-', p.id_pembelian))"
                    break
        
        # Query utama dengan dynamic faktur field
        query = f"""
            SELECT 
                p.id_pembelian,
                {faktur_field} as faktur,
                p.tanggal,
                COALESCE(s.nama_supplier, 'Supplier Tidak Diketahui') as supplier,
                COALESCE(s.nama_kontak, '-') as kontak,
                b.kode_barang,
                b.nama_barang as barang,
                dp.jumlah as item,
                dp.harga_beli as harga,
                (dp.jumlah * dp.harga_beli) as subtotal
            FROM pembelian p
            JOIN detail_pembelian dp ON p.id_pembelian = dp.id_pembelian
            JOIN detail_barang db ON dp.id_detail = db.id_detail
            JOIN barang b ON db.id_barang = b.id_barang
            LEFT JOIN supplier s ON b.id_supplier = s.id_supplier
            WHERE 1=1
        """

        params = []

        # Filter supplier dengan penanganan khusus
        if nama_supplier in ['Supplier Tidak Diketahui', 'Supplier Umum', '-']:
            query += " AND (s.nama_supplier IS NULL OR s.nama_supplier = '' OR s.nama_supplier = 'Supplier Tidak Diketahui')"
        else:
            query += " AND COALESCE(s.nama_supplier, 'Supplier Tidak Diketahui') = %s"
            params.append(nama_supplier)

        # Filter tanggal
        if tanggal_mulai:
            query += " AND DATE(p.tanggal) >= %s"
            params.append(tanggal_mulai)
        if tanggal_selesai:
            query += " AND DATE(p.tanggal) <= %s"
            params.append(tanggal_selesai)

        query += " ORDER BY p.tanggal DESC, p.id_pembelian DESC, b.nama_barang ASC"

        cur.execute(query, params)
        data = cur.fetchall()

        # Query summary
        summary_query = """
            SELECT 
                COUNT(DISTINCT p.id_pembelian) as total_transaksi,
                COALESCE(SUM(dp.jumlah * dp.harga_beli), 0) as total_pembelian,
                COALESCE(SUM(dp.jumlah), 0) as total_item
            FROM pembelian p
            JOIN detail_pembelian dp ON p.id_pembelian = dp.id_pembelian
            JOIN detail_barang db ON dp.id_detail = db.id_detail
            JOIN barang b ON db.id_barang = b.id_barang
            LEFT JOIN supplier s ON b.id_supplier = s.id_supplier
            WHERE 1=1
        """
        
        summary_params = []
        
        # Filter supplier untuk summary
        if nama_supplier in ['Supplier Tidak Diketahui', 'Supplier Umum', '-']:
            summary_query += " AND (s.nama_supplier IS NULL OR s.nama_supplier = '' OR s.nama_supplier = 'Supplier Tidak Diketahui')"
        else:
            summary_query += " AND COALESCE(s.nama_supplier, 'Supplier Tidak Diketahui') = %s"
            summary_params.append(nama_supplier)
            
        # Filter tanggal untuk summary
        if tanggal_mulai:
            summary_query += " AND DATE(p.tanggal) >= %s"
            summary_params.append(tanggal_mulai)
        if tanggal_selesai:
            summary_query += " AND DATE(p.tanggal) <= %s"
            summary_params.append(tanggal_selesai)

        cur.execute(summary_query, summary_params)
        summary_result = cur.fetchone()

        # Format data
        formatted_data = []
        total_keseluruhan = 0
        total_item = 0

        # Get kontak supplier untuk display
        supplier_kontak = '-'
        if data and len(data) > 0:
            supplier_kontak = data[0].get('kontak', '-')

        for row in data:
            # Handle faktur yang mungkin kosong
            faktur = row.get('faktur')
            if not faktur or faktur == 'NULL' or faktur == 'null':
                faktur = f"F-{row['id_pembelian']}"
                
            # Format tanggal
            tanggal = row['tanggal']
            if hasattr(tanggal, 'strftime'):
                tanggal_str = tanggal.strftime('%Y-%m-%d %H:%M:%S')
            else:
                tanggal_str = str(tanggal)

            item_data = {
                "id_pembelian": row['id_pembelian'],
                "faktur": faktur,
                "tanggal": tanggal_str,
                "supplier": row['supplier'],
                "kontak": row['kontak'],
                "kode_barang": row['kode_barang'],
                "barang": row['barang'],
                "item": int(row['item'] or 0),
                "harga": int(row['harga'] or 0),
                "subtotal": int(row['subtotal'] or 0)
            }
            formatted_data.append(item_data)
            
            total_keseluruhan += item_data['subtotal']
            total_item += item_data['item']

        cur.close()
        conn.close()

        # Prepare summary response
        summary = {
            "total_transaksi": int(summary_result['total_transaksi'] or 0),
            "total_pembelian": int(summary_result['total_pembelian'] or 0),
            "total_item": int(summary_result['total_item'] or 0),
            "total_keseluruhan": total_keseluruhan,
            "jumlah_item": len(formatted_data)
        }

        return jsonify({
            "error": False,
            "data": formatted_data,
            "anggota": nama_supplier,
            "kontak": supplier_kontak,
            "summary": summary
        })

    except Exception as e:
        tb = traceback.format_exc()
        print("❌ ERROR LAPORAN PEMBELIAN DETAIL A4:")
        print(tb)
        return jsonify({"error": True, "message": str(e), "trace": tb}), 500


# ===============================
# ===== API GET SUPPLIER LIST FOR AUTOCOMPLETE =====
# ===============================
@app.route("/api/supplier/autocomplete")
@login_required
def api_supplier_autocomplete():
    """Get list supplier untuk autocomplete"""
    try:
        search_term = request.args.get('q', '').strip()
        
        conn = get_db()
        cur = conn.cursor(dictionary=True)
        
        if search_term:
            query = """
                SELECT DISTINCT 
                    COALESCE(nama_supplier, 'Supplier Tidak Diketahui') as supplier_name,
                    COALESCE(nama_kontak, '-') as kontak
                FROM supplier 
                WHERE nama_supplier LIKE %s OR nama_kontak LIKE %s
                ORDER BY supplier_name
                LIMIT 10
            """
            search_pattern = f"%{search_term}%"
            cur.execute(query, (search_pattern, search_pattern))
        else:
            query = """
                SELECT DISTINCT 
                    COALESCE(nama_supplier, 'Supplier Tidak Diketahui') as supplier_name,
                    COALESCE(nama_kontak, '-') as kontak
                FROM supplier 
                ORDER BY supplier_name
                LIMIT 20
            """
            cur.execute(query)
        
        suppliers = cur.fetchall()
        cur.close()
        conn.close()
        
        return jsonify({
            "error": False,
            "suppliers": suppliers
        })
        
    except Exception as e:
        tb = traceback.format_exc()
        print(tb)
        return jsonify({"error": True, "message": str(e), "trace": tb}), 500


# ===============================
# ===== HALAMAN LAPORAN PEMBELIAN DETAIL A4 =====
# ===============================
@app.route("/laporan/pembelian-detail-a4")
@login_required
def laporan_pembelian_detail_a4():
    """Halaman laporan pembelian detail format A4"""
    # Ambil parameter filter jika ada
    tanggal_mulai = request.args.get('tanggal_mulai')
    tanggal_selesai = request.args.get('tanggal_selesai')
    nama_supplier = request.args.get('nama_supplier')
    nama_petugas = session.get('nama_petugas', 'Admin')

    return render_template(
        'laporan_pembelian_detail_a4.html',
        tanggal_mulai=tanggal_mulai,
        tanggal_selesai=tanggal_selesai,
        nama_supplier=nama_supplier,
        nama_petugas=nama_petugas,
        now=datetime.now
    )
    
# ===============================
# ===== Helper: Generate No Anggota (jika belum ada)
# ===============================
def generate_no_anggota():
    """Generate no anggota unik dengan format CUST-XXXXXX"""
    conn = get_db()
    cur = conn.cursor()
    
    while True:
        # Generate random 6 digit alphanumeric
        random_code = ''.join(random.choices(string.ascii_uppercase + string.digits, k=6))
        no_anggota = f"CUST-{random_code}"
        
        # Check if code already exists
        cur.execute("SELECT COUNT(*) FROM customer WHERE no_anggota = %s", (no_anggota,))
        if cur.fetchone()[0] == 0:
            cur.close()
            conn.close()
            return no_anggota

# ===============================
# ===== Helper: Generate Kode Voucher
# ===============================
def generate_kode_voucher():
    """Generate kode voucher unik dengan format VCH-XXXXXX"""
    conn = get_db()
    cur = conn.cursor()
    
    while True:
        # Generate random 6 digit alphanumeric
        random_code = ''.join(random.choices(string.ascii_uppercase + string.digits, k=6))
        kode = f"VCH-{random_code}"
        
        # Check if code already exists
        cur.execute("SELECT COUNT(*) FROM customer_vouchers WHERE kode_voucher = %s", (kode,))
        if cur.fetchone()[0] == 0:
            cur.close()
            conn.close()
            return kode

# ===============================
# ===== API CUSTOMER ============
# ===============================

@app.route("/api/customer", methods=["GET"])
@login_required
def api_list_customer():
    """Get list semua customer dengan stats"""
    try:
        conn = get_db()
        cur = conn.cursor(dictionary=True)
        
        # Get all customers
        cur.execute("""
            SELECT 
                id_customer,
                no_anggota,
                nama_customer,
                telepon,
                email,
                alamat,
                tipe,
                catatan,
                status,
                total_pembelian,
                dibuat_pada,
                diperbarui_pada
            FROM customer
            ORDER BY nama_customer ASC
        """)
        customers = cur.fetchall()
        
        # Convert datetime to string & format numbers
        for c in customers:
            if c.get('dibuat_pada'):
                c['dibuat_pada'] = c['dibuat_pada'].strftime('%Y-%m-%d %H:%M:%S')
            if c.get('diperbarui_pada'):
                c['diperbarui_pada'] = c['diperbarui_pada'].strftime('%Y-%m-%d %H:%M:%S')
            if c.get('total_pembelian'):
                c['total_pembelian'] = float(c['total_pembelian'])
        
        # Calculate stats
        total = len(customers)
        aktif = len([c for c in customers if c['status'] == 'aktif'])
        vip = len([c for c in customers if c['tipe'] == 'vip'])
        
        # Customer baru (dibuat dalam 30 hari terakhir)
        from datetime import datetime, timedelta
        thirty_days_ago = datetime.now() - timedelta(days=30)
        baru = len([c for c in customers if c.get('dibuat_pada') and 
                   datetime.strptime(c['dibuat_pada'], '%Y-%m-%d %H:%M:%S') > thirty_days_ago])
        
        stats = {
            'total': total,
            'aktif': aktif,
            'vip': vip,
            'baru': baru
        }
        
        cur.close()
        conn.close()
        
        return jsonify({
            "error": False,
            "customers": customers,
            "stats": stats
        })
        
    except Exception as e:
        tb = traceback.format_exc()
        print(tb)
        return jsonify({"error": True, "message": str(e), "trace": tb}), 500

@app.route("/api/customer/<int:id_customer>", methods=["GET"])
@login_required
def api_get_customer(id_customer):
    """Get detail customer by ID"""
    try:
        conn = get_db()
        cur = conn.cursor(dictionary=True)
        
        cur.execute("""
            SELECT 
                id_customer,
                no_anggota,
                nama_customer,
                telepon,
                email,
                alamat,
                tipe,
                catatan,
                status,
                total_pembelian,
                dibuat_pada,
                diperbarui_pada
            FROM customer
            WHERE id_customer = %s
        """, (id_customer,))
        
        customer = cur.fetchone()
        cur.close()
        conn.close()
        
        if not customer:
            return jsonify({"error": True, "message": "Customer tidak ditemukan"}), 404
        
        # Convert data
        if customer.get('dibuat_pada'):
            customer['dibuat_pada'] = customer['dibuat_pada'].strftime('%Y-%m-%d %H:%M:%S')
        if customer.get('diperbarui_pada'):
            customer['diperbarui_pada'] = customer['diperbarui_pada'].strftime('%Y-%m-%d %H:%M:%S')
        if customer.get('total_pembelian'):
            customer['total_pembelian'] = float(customer['total_pembelian'])
        
        return jsonify({
            "error": False,
            **customer
        })
        
    except Exception as e:
        tb = traceback.format_exc()
        print(tb)
        return jsonify({"error": True, "message": str(e), "trace": tb}), 500

@app.route("/api/customer", methods=["POST"])
@login_required
def api_tambah_customer():
    """Tambah customer baru"""
    try:
        data = request.get_json(force=True)
        
        no_anggota = data.get("no_anggota", "").strip()
        nama_customer = data.get("nama_customer", "").strip()
        telepon = data.get("telepon", "").strip()
        email = data.get("email", "").strip()
        alamat = data.get("alamat", "").strip()
        tipe = data.get("tipe", "reguler")
        catatan = data.get("catatan", "").strip()
        status = data.get("status", "aktif")
        
        # Validasi
        if not nama_customer or not telepon:
            return jsonify({"error": True, "message": "Nama dan telepon wajib diisi!"}), 400
        
        if len(telepon) < 10 or len(telepon) > 15:
            return jsonify({"error": True, "message": "Nomor telepon tidak valid (10-15 digit)!"}), 400
        
        # Generate no_anggota jika kosong
        if not no_anggota:
            no_anggota = generate_no_anggota()
        
        conn = get_db()
        cur = conn.cursor()
        
        # Cek duplikasi no_anggota
        cur.execute("SELECT COUNT(*) FROM customer WHERE no_anggota = %s", (no_anggota,))
        if cur.fetchone()[0] > 0:
            cur.close()
            conn.close()
            return jsonify({"error": True, "message": "No anggota sudah digunakan!"}), 400
        
        # Cek duplikasi telepon
        cur.execute("SELECT COUNT(*) FROM customer WHERE telepon = %s", (telepon,))
        if cur.fetchone()[0] > 0:
            cur.close()
            conn.close()
            return jsonify({"error": True, "message": "Nomor telepon sudah terdaftar!"}), 400
        
        # Insert
        cur.execute("""
            INSERT INTO customer 
            (no_anggota, nama_customer, telepon, email, alamat, tipe, catatan, status)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        """, (no_anggota, nama_customer, telepon, email or None, alamat or None, 
              tipe, catatan or None, status))
        
        id_customer = cur.lastrowid
        conn.commit()
        cur.close()
        conn.close()
        
        return jsonify({
            "error": False,
            "message": "✅ Customer berhasil ditambahkan!",
            "id_customer": id_customer,
            "no_anggota": no_anggota
        })
        
    except Exception as e:
        tb = traceback.format_exc()
        print(tb)
        return jsonify({"error": True, "message": str(e), "trace": tb}), 500

@app.route("/api/customer/<int:id_customer>", methods=["PUT"])
@login_required
def api_update_customer(id_customer):
    """Update customer"""
    try:
        data = request.get_json(force=True)
        
        no_anggota = data.get("no_anggota", "").strip()
        nama_customer = data.get("nama_customer", "").strip()
        telepon = data.get("telepon", "").strip()
        email = data.get("email", "").strip()
        alamat = data.get("alamat", "").strip()
        tipe = data.get("tipe", "reguler")
        catatan = data.get("catatan", "").strip()
        status = data.get("status", "aktif")
        
        # Validasi
        if not no_anggota or not nama_customer or not telepon:
            return jsonify({"error": True, "message": "No anggota, nama dan telepon wajib diisi!"}), 400
        
        if len(telepon) < 10 or len(telepon) > 15:
            return jsonify({"error": True, "message": "Nomor telepon tidak valid (10-15 digit)!"}), 400
        
        conn = get_db()
        cur = conn.cursor()
        
        # Cek customer exists
        cur.execute("SELECT id_customer FROM customer WHERE id_customer = %s", (id_customer,))
        if not cur.fetchone():
            cur.close()
            conn.close()
            return jsonify({"error": True, "message": "Customer tidak ditemukan!"}), 404
        
        # Cek duplikasi no_anggota (selain diri sendiri)
        cur.execute("SELECT COUNT(*) FROM customer WHERE no_anggota = %s AND id_customer != %s", 
                   (no_anggota, id_customer))
        if cur.fetchone()[0] > 0:
            cur.close()
            conn.close()
            return jsonify({"error": True, "message": "No anggota sudah digunakan customer lain!"}), 400
        
        # Cek duplikasi telepon (selain diri sendiri)
        cur.execute("SELECT COUNT(*) FROM customer WHERE telepon = %s AND id_customer != %s", 
                   (telepon, id_customer))
        if cur.fetchone()[0] > 0:
            cur.close()
            conn.close()
            return jsonify({"error": True, "message": "Nomor telepon sudah digunakan customer lain!"}), 400
        
        # Update
        cur.execute("""
            UPDATE customer SET
                no_anggota = %s,
                nama_customer = %s,
                telepon = %s,
                email = %s,
                alamat = %s,
                tipe = %s,
                catatan = %s,
                status = %s
            WHERE id_customer = %s
        """, (no_anggota, nama_customer, telepon, email or None, alamat or None,
              tipe, catatan or None, status, id_customer))
        
        conn.commit()
        cur.close()
        conn.close()
        
        return jsonify({
            "error": False,
            "message": "✅ Customer berhasil diupdate!"
        })
        
    except Exception as e:
        tb = traceback.format_exc()
        print(tb)
        return jsonify({"error": True, "message": str(e), "trace": tb}), 500

@app.route("/api/customer/<int:id_customer>", methods=["DELETE"])
@login_required
def api_hapus_customer(id_customer):
    """Hapus customer"""
    try:
        conn = get_db()
        cur = conn.cursor(dictionary=True)
        
        # Cek customer exists
        cur.execute("SELECT nama_customer FROM customer WHERE id_customer = %s", (id_customer,))
        customer = cur.fetchone()
        
        if not customer:
            cur.close()
            conn.close()
            return jsonify({"error": True, "message": "Customer tidak ditemukan!"}), 404
        
        # Cek apakah customer punya transaksi
        cur.execute("SELECT COUNT(*) as total FROM penjualan WHERE id_customer = %s", (id_customer,))
        total_transaksi = cur.fetchone()['total']
        
        if total_transaksi > 0:
            cur.close()
            conn.close()
            return jsonify({
                "error": True,
                "message": f"Customer '{customer['nama_customer']}' tidak bisa dihapus karena sudah memiliki {total_transaksi} transaksi!"
            }), 400
        
        # Hapus voucher customer dulu
        cur.execute("DELETE FROM customer_vouchers WHERE id_customer = %s", (id_customer,))
        
        # Hapus customer
        cur.execute("DELETE FROM customer WHERE id_customer = %s", (id_customer,))
        conn.commit()
        cur.close()
        conn.close()
        
        return jsonify({
            "error": False,
            "message": f"✅ Customer '{customer['nama_customer']}' berhasil dihapus!"
        })
        
    except Exception as e:
        tb = traceback.format_exc()
        print(tb)
        return jsonify({"error": True, "message": str(e), "trace": tb}), 500

# ===============================
# ===== API VOUCHER SETTINGS ====
# ===============================

@app.route("/api/voucher-settings", methods=["GET"])
@login_required
def api_list_voucher_settings():
    """Get list semua setting voucher"""
    try:
        conn = get_db()
        cur = conn.cursor(dictionary=True)
        
        cur.execute("""
            SELECT 
                id_voucher_setting,
                nama_voucher,
                minimal_pembelian,
                nilai_voucher,
                keterangan,
                status,
                dibuat_pada,
                diperbarui_pada
            FROM voucher_settings
            ORDER BY minimal_pembelian ASC
        """)
        settings = cur.fetchall()
        
        # Convert datetime to string
        for s in settings:
            if s.get('dibuat_pada'):
                s['dibuat_pada'] = s['dibuat_pada'].strftime('%Y-%m-%d %H:%M:%S')
            if s.get('diperbarui_pada'):
                s['diperbarui_pada'] = s['diperbarui_pada'].strftime('%Y-%m-%d %H:%M:%S')
            s['minimal_pembelian'] = int(s['minimal_pembelian'])
            s['nilai_voucher'] = int(s['nilai_voucher'])
        
        cur.close()
        conn.close()
        
        return jsonify({
            "error": False,
            "settings": settings,
            "total": len(settings)
        })
        
    except Exception as e:
        tb = traceback.format_exc()
        print(tb)
        return jsonify({"error": True, "message": str(e), "trace": tb}), 500

@app.route("/api/voucher-settings/<int:id_voucher_setting>", methods=["GET"])
@login_required
def api_get_voucher_setting(id_voucher_setting):
    """Get detail setting voucher by ID"""
    try:
        conn = get_db()
        cur = conn.cursor(dictionary=True)
        
        cur.execute("""
            SELECT 
                id_voucher_setting,
                nama_voucher,
                minimal_pembelian,
                nilai_voucher,
                keterangan,
                status,
                dibuat_pada,
                diperbarui_pada
            FROM voucher_settings
            WHERE id_voucher_setting = %s
        """, (id_voucher_setting,))
        
        setting = cur.fetchone()
        cur.close()
        conn.close()
        
        if not setting:
            return jsonify({"error": True, "message": "Setting voucher tidak ditemukan"}), 404
        
        # Convert data
        if setting.get('dibuat_pada'):
            setting['dibuat_pada'] = setting['dibuat_pada'].strftime('%Y-%m-%d %H:%M:%S')
        if setting.get('diperbarui_pada'):
            setting['diperbarui_pada'] = setting['diperbarui_pada'].strftime('%Y-%m-%d %H:%M:%S')
        setting['minimal_pembelian'] = int(setting['minimal_pembelian'])
        setting['nilai_voucher'] = int(setting['nilai_voucher'])
        
        return jsonify({
            "error": False,
            **setting
        })
        
    except Exception as e:
        tb = traceback.format_exc()
        print(tb)
        return jsonify({"error": True, "message": str(e), "trace": tb}), 500

@app.route("/api/voucher-settings", methods=["POST"])
@login_required
def api_tambah_voucher_setting():
    """Tambah setting voucher baru"""
    try:
        data = request.get_json(force=True)
        
        nama_voucher = data.get("nama_voucher", "").strip()
        minimal_pembelian = int(data.get("minimal_pembelian", 0))
        nilai_voucher = int(data.get("nilai_voucher", 0))
        keterangan = data.get("keterangan", "").strip()
        status = data.get("status", "aktif")
        
        # Validasi
        if not nama_voucher:
            return jsonify({"error": True, "message": "Nama voucher wajib diisi!"}), 400
        
        if minimal_pembelian <= 0:
            return jsonify({"error": True, "message": "Minimal pembelian harus lebih dari 0!"}), 400
        
        if nilai_voucher <= 0:
            return jsonify({"error": True, "message": "Nilai voucher harus lebih dari 0!"}), 400
        
        if nilai_voucher >= minimal_pembelian:
            return jsonify({"error": True, "message": "Nilai voucher tidak boleh lebih besar atau sama dengan minimal pembelian!"}), 400
        
        conn = get_db()
        cur = conn.cursor()
        
        cur.execute("""
            INSERT INTO voucher_settings 
            (nama_voucher, minimal_pembelian, nilai_voucher, keterangan, status)
            VALUES (%s, %s, %s, %s, %s)
        """, (nama_voucher, minimal_pembelian, nilai_voucher, keterangan or None, status))
        
        id_voucher_setting = cur.lastrowid
        conn.commit()
        cur.close()
        conn.close()
        
        return jsonify({
            "error": False,
            "message": "✅ Setting voucher berhasil ditambahkan!",
            "id_voucher_setting": id_voucher_setting
        })
        
    except Exception as e:
        tb = traceback.format_exc()
        print(tb)
        return jsonify({"error": True, "message": str(e), "trace": tb}), 500

@app.route("/api/voucher-settings/<int:id_voucher_setting>", methods=["PUT"])
@login_required
def api_update_voucher_setting(id_voucher_setting):
    """Update setting voucher"""
    try:
        data = request.get_json(force=True)
        
        nama_voucher = data.get("nama_voucher", "").strip()
        minimal_pembelian = int(data.get("minimal_pembelian", 0))
        nilai_voucher = int(data.get("nilai_voucher", 0))
        keterangan = data.get("keterangan", "").strip()
        status = data.get("status", "aktif")
        
        # Validasi
        if not nama_voucher:
            return jsonify({"error": True, "message": "Nama voucher wajib diisi!"}), 400
        
        if minimal_pembelian <= 0:
            return jsonify({"error": True, "message": "Minimal pembelian harus lebih dari 0!"}), 400
        
        if nilai_voucher <= 0:
            return jsonify({"error": True, "message": "Nilai voucher harus lebih dari 0!"}), 400
        
        if nilai_voucher >= minimal_pembelian:
            return jsonify({"error": True, "message": "Nilai voucher tidak boleh lebih besar atau sama dengan minimal pembelian!"}), 400
        
        conn = get_db()
        cur = conn.cursor()
        
        # Cek apakah setting exists
        cur.execute("SELECT id_voucher_setting FROM voucher_settings WHERE id_voucher_setting = %s", (id_voucher_setting,))
        if not cur.fetchone():
            cur.close()
            conn.close()
            return jsonify({"error": True, "message": "Setting voucher tidak ditemukan!"}), 404
        
        cur.execute("""
            UPDATE voucher_settings SET
                nama_voucher = %s,
                minimal_pembelian = %s,
                nilai_voucher = %s,
                keterangan = %s,
                status = %s
            WHERE id_voucher_setting = %s
        """, (nama_voucher, minimal_pembelian, nilai_voucher, keterangan or None, status, id_voucher_setting))
        
        conn.commit()
        cur.close()
        conn.close()
        
        return jsonify({
            "error": False,
            "message": "✅ Setting voucher berhasil diupdate!"
        })
        
    except Exception as e:
        tb = traceback.format_exc()
        print(tb)
        return jsonify({"error": True, "message": str(e), "trace": tb}), 500

@app.route("/api/voucher-settings/<int:id_voucher_setting>", methods=["DELETE"])
@login_required
def api_hapus_voucher_setting(id_voucher_setting):
    """Hapus setting voucher"""
    try:
        conn = get_db()
        cur = conn.cursor(dictionary=True)
        
        # Cek apakah setting exists
        cur.execute("SELECT nama_voucher FROM voucher_settings WHERE id_voucher_setting = %s", (id_voucher_setting,))
        setting = cur.fetchone()
        
        if not setting:
            cur.close()
            conn.close()
            return jsonify({"error": True, "message": "Setting voucher tidak ditemukan!"}), 404
        
        # Cek apakah ada voucher customer yang menggunakan setting ini
        cur.execute("SELECT COUNT(*) as total FROM customer_vouchers WHERE id_voucher_setting = %s", (id_voucher_setting,))
        total_vouchers = cur.fetchone()['total']
        
        if total_vouchers > 0:
            cur.close()
            conn.close()
            return jsonify({
                "error": True,
                "message": f"Setting voucher '{setting['nama_voucher']}' tidak bisa dihapus karena sudah digunakan oleh {total_vouchers} voucher customer!"
            }), 400
        
        # Hapus setting
        cur.execute("DELETE FROM voucher_settings WHERE id_voucher_setting = %s", (id_voucher_setting,))
        conn.commit()
        cur.close()
        conn.close()
        
        return jsonify({
            "error": False,
            "message": f"✅ Setting voucher '{setting['nama_voucher']}' berhasil dihapus!"
        })
        
    except Exception as e:
        tb = traceback.format_exc()
        print(tb)
        return jsonify({"error": True, "message": str(e), "trace": tb}), 500


# ===============================
# ===== API VOUCHER STATS =======
# ===============================

@app.route("/api/voucher-stats", methods=["GET"])
@login_required
def api_voucher_stats():
    """Get ringkasan jumlah voucher customer"""
    try:
        conn = get_db()
        cur = conn.cursor(dictionary=True)

        cur.execute("""
            SELECT
                COUNT(*) AS total_vouchers,
                SUM(CASE WHEN status = 'tersedia' THEN 1 ELSE 0 END) AS tersedia,
                SUM(CASE WHEN status = 'digunakan' THEN 1 ELSE 0 END) AS digunakan
            FROM customer_vouchers
        """)
        row = cur.fetchone() or {}

        cur.close()
        conn.close()

        return jsonify({
            "error": False,
            "total_vouchers": int(row.get('total_vouchers') or 0),
            "tersedia": int(row.get('tersedia') or 0),
            "digunakan": int(row.get('digunakan') or 0)
        })

    except Exception as e:
        tb = traceback.format_exc()
        print(tb)
        return jsonify({"error": True, "message": str(e), "trace": tb}), 500

# ===============================
# ===== API CUSTOMER VOUCHERS ===
# ===============================

@app.route("/api/customer/<int:id_customer>/vouchers", methods=["GET"])
@login_required
def api_get_customer_vouchers(id_customer):
    """Get list voucher yang dimiliki customer"""
    try:
        conn = get_db()
        cur = conn.cursor(dictionary=True)
        
        cur.execute("""
            SELECT 
                cv.id_customer_voucher,
                cv.id_voucher_setting,
                cv.kode_voucher,
                cv.status,
                cv.tanggal_diberikan,
                cv.tanggal_digunakan,
                vs.nama_voucher,
                vs.minimal_pembelian,
                vs.nilai_voucher
            FROM customer_vouchers cv
            JOIN voucher_settings vs ON cv.id_voucher_setting = vs.id_voucher_setting
            WHERE cv.id_customer = %s
            ORDER BY cv.status ASC, cv.tanggal_diberikan DESC
        """, (id_customer,))
        
        vouchers = cur.fetchall()
        
        # Convert data
        for v in vouchers:
            if v.get('tanggal_diberikan'):
                v['tanggal_diberikan'] = v['tanggal_diberikan'].strftime('%Y-%m-%d %H:%M:%S')
            if v.get('tanggal_digunakan'):
                v['tanggal_digunakan'] = v['tanggal_digunakan'].strftime('%Y-%m-%d %H:%M:%S')
            v['minimal_pembelian'] = int(v['minimal_pembelian'])
            v['nilai_voucher'] = int(v['nilai_voucher'])
        
        cur.close()
        conn.close()
        
        return jsonify({
            "error": False,
            "vouchers": vouchers,
            "total": len(vouchers)
        })
        
    except Exception as e:
        tb = traceback.format_exc()
        print(tb)
        return jsonify({"error": True, "message": str(e), "trace": tb}), 500

@app.route("/api/customer/<int:id_customer>/give-voucher", methods=["POST"])
@login_required
def api_give_voucher_to_customer(id_customer):
    """Berikan voucher ke customer berdasarkan total pembelian"""
    try:
        data = request.get_json(force=True)
        id_voucher_setting = data.get("id_voucher_setting")
        
        if not id_voucher_setting:
            return jsonify({"error": True, "message": "ID voucher setting wajib diisi!"}), 400
        
        conn = get_db()
        cur = conn.cursor(dictionary=True)
        
        # Cek customer
        cur.execute("SELECT nama_customer, total_pembelian FROM customer WHERE id_customer = %s", (id_customer,))
        customer = cur.fetchone()
        
        if not customer:
            cur.close()
            conn.close()
            return jsonify({"error": True, "message": "Customer tidak ditemukan!"}), 404
        
        # Cek voucher setting
        cur.execute("""
            SELECT nama_voucher, minimal_pembelian, nilai_voucher, status 
            FROM voucher_settings 
            WHERE id_voucher_setting = %s
        """, (id_voucher_setting,))
        
        setting = cur.fetchone()
        
        if not setting:
            cur.close()
            conn.close()
            return jsonify({"error": True, "message": "Setting voucher tidak ditemukan!"}), 404
        
        if setting['status'] != 'aktif':
            cur.close()
            conn.close()
            return jsonify({"error": True, "message": "Voucher ini sedang tidak aktif!"}), 400

        # Cegah duplikasi: voucher setting yang sama hanya boleh diberikan sekali per customer
        cur.execute("""
            SELECT COUNT(*) AS total
            FROM customer_vouchers
            WHERE id_customer = %s AND id_voucher_setting = %s
        """, (id_customer, id_voucher_setting))
        existing_total = int((cur.fetchone() or {}).get('total') or 0)

        if existing_total > 0:
            cur.close()
            conn.close()
            return jsonify({
                "error": True,
                "message": f"Voucher '{setting['nama_voucher']}' sudah pernah diberikan ke customer ini!"
            }), 400
        
        # Validasi total pembelian customer
        total_pembelian = float(customer['total_pembelian'] or 0)
        minimal_pembelian = float(setting['minimal_pembelian'])
        
        if total_pembelian < minimal_pembelian:
            cur.close()
            conn.close()
            return jsonify({
                "error": True,
                "message": f"Total pembelian customer (Rp {int(total_pembelian):,}) belum mencapai minimal pembelian voucher (Rp {int(minimal_pembelian):,})!"
            }), 400
        
        # Generate kode voucher
        kode_voucher = generate_kode_voucher()
        
        # Insert voucher
        cur.execute("""
            INSERT INTO customer_vouchers 
            (id_customer, id_voucher_setting, kode_voucher, status)
            VALUES (%s, %s, %s, 'tersedia')
        """, (id_customer, id_voucher_setting, kode_voucher))
        
        conn.commit()
        cur.close()
        conn.close()
        
        return jsonify({
            "error": False,
            "message": f"✅ Voucher '{setting['nama_voucher']}' berhasil diberikan ke {customer['nama_customer']}!",
            "kode_voucher": kode_voucher,
            "nilai_voucher": int(setting['nilai_voucher'])
        })
        
    except Exception as e:
        tb = traceback.format_exc()
        print(tb)
        return jsonify({"error": True, "message": str(e), "trace": tb}), 500

@app.route("/api/check-customer-eligibility/<int:id_customer>", methods=["GET"])
@login_required
def api_check_customer_voucher_eligibility(id_customer):
    """Cek voucher apa saja yang bisa didapat customer berdasarkan total pembelian"""
    try:
        conn = get_db()
        cur = conn.cursor(dictionary=True)
        
        # Get customer total pembelian
        cur.execute("SELECT nama_customer, total_pembelian FROM customer WHERE id_customer = %s", (id_customer,))
        customer = cur.fetchone()
        
        if not customer:
            cur.close()
            conn.close()
            return jsonify({"error": True, "message": "Customer tidak ditemukan!"}), 404
        
        total_pembelian = float(customer['total_pembelian'] or 0)
        
        # Get eligible vouchers
        cur.execute("""
            SELECT 
                id_voucher_setting,
                nama_voucher,
                minimal_pembelian,
                nilai_voucher,
                keterangan
            FROM voucher_settings
            WHERE status = 'aktif' AND minimal_pembelian <= %s
            ORDER BY minimal_pembelian DESC
        """, (total_pembelian,))
        
        eligible_vouchers = cur.fetchall()
        
        # Convert data
        for v in eligible_vouchers:
            v['minimal_pembelian'] = int(v['minimal_pembelian'])
            v['nilai_voucher'] = int(v['nilai_voucher'])
        
        cur.close()
        conn.close()
        
        return jsonify({
            "error": False,
            "customer": customer['nama_customer'],
            "total_pembelian": int(total_pembelian),
            "eligible_vouchers": eligible_vouchers,
            "total_eligible": len(eligible_vouchers)
        })
        
    except Exception as e:
        tb = traceback.format_exc()
        print(tb)
        return jsonify({"error": True, "message": str(e), "trace": tb}), 500

# ===============================
# ===== API CEK VOUCHER CUSTOMER BY TELEPON
# ===============================
@app.route("/api/check-voucher-by-phone/<telepon>", methods=["GET"])
@login_required
def api_check_voucher_by_phone(telepon):
    """Cek voucher yang tersedia untuk customer berdasarkan nomor telepon"""
    try:
        conn = get_db()
        cur = conn.cursor(dictionary=True)
        
        # Cari customer berdasarkan telepon
        cur.execute("""
            SELECT id_customer, nama_customer, telepon
            FROM customer
            WHERE telepon = %s
        """, (telepon,))
        
        customer = cur.fetchone()
        
        if not customer:
            cur.close()
            conn.close()
            return jsonify({
                "error": False,
                "has_customer": False,
                "message": "Nomor telepon belum terdaftar sebagai customer"
            })
        
        # Ambil voucher yang tersedia (status = 'tersedia')
        cur.execute("""
            SELECT 
                cv.id_customer_voucher,
                cv.kode_voucher,
                cv.tanggal_diberikan,
                vs.nama_voucher,
                vs.minimal_pembelian,
                vs.nilai_voucher
            FROM customer_vouchers cv
            JOIN voucher_settings vs ON cv.id_voucher_setting = vs.id_voucher_setting
            WHERE cv.id_customer = %s AND cv.status = 'tersedia'
            ORDER BY vs.nilai_voucher DESC
        """, (customer['id_customer'],))
        
        vouchers = cur.fetchall()
        
        # Convert data
        for v in vouchers:
            if v.get('tanggal_diberikan'):
                v['tanggal_diberikan'] = v['tanggal_diberikan'].strftime('%d/%m/%Y')
            v['minimal_pembelian'] = int(v['minimal_pembelian'])
            v['nilai_voucher'] = int(v['nilai_voucher'])
        
        cur.close()
        conn.close()
        
        return jsonify({
            "error": False,
            "has_customer": True,
            "customer": {
                "id_customer": customer['id_customer'],
                "nama_customer": customer['nama_customer'],
                "telepon": customer['telepon']
            },
            "vouchers": vouchers,
            "total_vouchers": len(vouchers)
        })
        
    except Exception as e:
        tb = traceback.format_exc()
        print(tb)
        return jsonify({"error": True, "message": str(e), "trace": tb}), 500

# ===============================
# ===== API GUNAKAN VOUCHER =====
# ===============================
@app.route("/api/use-voucher", methods=["POST"])
@login_required
def api_use_voucher():
    """Tandai voucher sebagai digunakan"""
    try:
        data = request.get_json(force=True)
        id_customer_voucher = data.get("id_customer_voucher")
        
        if not id_customer_voucher:
            return jsonify({"error": True, "message": "ID voucher tidak valid!"}), 400
        
        conn = get_db()
        cur = conn.cursor(dictionary=True)
        
        # Cek voucher
        cur.execute("""
            SELECT status FROM customer_vouchers 
            WHERE id_customer_voucher = %s
        """, (id_customer_voucher,))
        
        voucher = cur.fetchone()
        
        if not voucher:
            cur.close()
            conn.close()
            return jsonify({"error": True, "message": "Voucher tidak ditemukan!"}), 404
        
        if voucher['status'] != 'tersedia':
            cur.close()
            conn.close()
            return jsonify({"error": True, "message": "Voucher sudah digunakan!"}), 400
        
        # Update status voucher
        cur.execute("""
            UPDATE customer_vouchers 
            SET status = 'digunakan', tanggal_digunakan = NOW()
            WHERE id_customer_voucher = %s
        """, (id_customer_voucher,))
        
        conn.commit()
        cur.close()
        conn.close()
        
        return jsonify({
            "error": False,
            "message": "✅ Voucher berhasil digunakan!"
        })
        
    except Exception as e:
        tb = traceback.format_exc()
        print(tb)
        return jsonify({"error": True, "message": str(e), "trace": tb}), 500

# ===============================
# ===== API FIX MISSING VOUCHERS =
# ===============================
@app.route("/api/fix-missing-vouchers", methods=["POST"])
@login_required
@role_required('admin')
def api_fix_missing_vouchers():
    """Perbaiki voucher yang belum diberikan ke customer"""
    try:
        conn = get_db()
        cur = conn.cursor(dictionary=True)
        
        # Cari semua customer yang mencapai minimal pembelian tapi belum dapat voucher
        cur.execute("""
            SELECT 
                c.id_customer,
                c.nama_customer,
                c.total_pembelian,
                vs.id_voucher_setting,
                vs.nama_voucher,
                vs.minimal_pembelian,
                vs.nilai_voucher
            FROM customer c
            CROSS JOIN voucher_settings vs
            WHERE vs.status = 'aktif'
            AND c.total_pembelian >= vs.minimal_pembelian
            AND NOT EXISTS (
                SELECT 1 FROM customer_vouchers cv
                WHERE cv.id_customer = c.id_customer
                AND cv.id_voucher_setting = vs.id_voucher_setting
            )
            ORDER BY c.id_customer, vs.minimal_pembelian
        """)
        
        missing_vouchers = cur.fetchall()
        
        vouchers_issued = []
        
        for mv in missing_vouchers:
            # Generate kode voucher
            kode_voucher = generate_kode_voucher()
            
            cur.execute("""
                INSERT INTO customer_vouchers 
                (id_customer, id_voucher_setting, kode_voucher, status, tanggal_diberikan)
                VALUES (%s, %s, %s, 'tersedia', NOW())
            """, (mv['id_customer'], mv['id_voucher_setting'], kode_voucher))
            
            vouchers_issued.append({
                'customer': mv['nama_customer'],
                'total_pembelian': int(mv['total_pembelian']),
                'kode_voucher': kode_voucher,
                'nama_voucher': mv['nama_voucher'],
                'nilai_voucher': int(mv['nilai_voucher']),
                'minimal_pembelian': int(mv['minimal_pembelian'])
            })
        
        conn.commit()
        cur.close()
        conn.close()
        
        return jsonify({
            "error": False,
            "message": f" Berhasil memberikan {len(vouchers_issued)} voucher yang missing!",
            "vouchers_issued": vouchers_issued,
            "total_fixed": len(vouchers_issued)
        })
        
    except Exception as e:
        tb = traceback.format_exc()
        print(tb)
        return jsonify({"error": True, "message": str(e), "trace": tb}), 500

@app.route("/api/supplier", methods=["GET"])
@login_required
def get_suppliers():
    try:
        conn = get_db()
        cur = conn.cursor(dictionary=True)
        cur.execute("""
            SELECT id_supplier, kode_supplier, nama_supplier, 
                   nama_kontak, telepon, email, alamat, 
                   keterangan, status
            FROM supplier 
            WHERE status = 'aktif'
            ORDER BY nama_supplier
        """)
        suppliers = cur.fetchall()
        cur.close()
        conn.close()
        
        return jsonify({
            "error": False,
            "suppliers": suppliers
        })
    except Exception as e:
        return jsonify({
            "error": True,
            "message": str(e)
        }), 500

# ===============================
# ===== CETAK ULANG STRUK ========
# ===============================

@app.route("/cetak-ulang-struk")
@login_required
def cetak_ulang_struk():
    """Halaman utama cetak ulang struk"""
    return render_template("cetak_ulang_struk.html", nama_petugas=session.get('nama_petugas'))

@app.route("/api/struk/search", methods=["GET"])
@login_required
def api_search_struk():
    """API untuk mencari struk berdasarkan kriteria"""
    try:
        keyword = request.args.get('keyword', '').strip()
        tipe = request.args.get('tipe', 'semua')  # semua, penjualan, pembelian
        tanggal_mulai = request.args.get('tanggal_mulai', '')
        tanggal_selesai = request.args.get('tanggal_selesai', '')
        limit = int(request.args.get('limit', 100))
        
        conn = get_db()
        cur = conn.cursor(dictionary=True)
        
        # QUERY untuk penjualan
        if tipe in ['semua', 'penjualan']:
            query_penjualan = """
                SELECT 
                    'penjualan' as tipe,
                    p.id_penjualan as id_transaksi,
                    p.faktur as nomor_faktur,
                    p.tanggal,
                    COALESCE(p.nama_pembeli, c.nama_customer, 'Customer') as nama_pelanggan,
                    p.no_anggota,
                    COALESCE(p.nomor_telepon, c.telepon, '-') as nomor_telepon,
                    p.total_harga as total,
                    p.metode_pembayaran,
                    p.uang_dibayar,
                    p.kembalian,
                    pt.nama_petugas as nama_kasir,
                    SUM(dp.jumlah) as jumlah_item
                FROM penjualan p
                LEFT JOIN detail_penjualan dp ON p.id_penjualan = dp.id_penjualan
                LEFT JOIN customer c ON p.no_anggota = c.no_anggota
                LEFT JOIN petugas pt ON p.id_petugas = pt.id_petugas
                WHERE 1=1
            """
            
            params_penjualan = []
            
            if keyword:
                query_penjualan += " AND (p.faktur LIKE %s OR p.nama_pembeli LIKE %s OR c.nama_customer LIKE %s OR p.no_anggota LIKE %s)"
                search_pattern = f"%{keyword}%"
                params_penjualan.extend([search_pattern, search_pattern, search_pattern, search_pattern])
            
            if tanggal_mulai:
                query_penjualan += " AND DATE(p.tanggal) >= %s"
                params_penjualan.append(tanggal_mulai)
            
            if tanggal_selesai:
                query_penjualan += " AND DATE(p.tanggal) <= %s"
                params_penjualan.append(tanggal_selesai)
            
            query_penjualan += " GROUP BY p.id_penjualan, p.faktur, p.tanggal, p.nama_pembeli, c.nama_customer, p.no_anggota, p.nomor_telepon, c.telepon, p.total_harga, p.metode_pembayaran, p.uang_dibayar, p.kembalian, pt.nama_petugas ORDER BY p.tanggal DESC LIMIT %s"
            params_penjualan.append(limit)
            
            cur.execute(query_penjualan, params_penjualan)
            struk_penjualan = cur.fetchall()
        else:
            struk_penjualan = []
        
        # QUERY untuk pembelian
        if tipe in ['semua', 'pembelian']:
            query_pembelian = """
                SELECT 
                    'pembelian' as tipe,
                    pb.id_pembelian as id_transaksi,
                    pb.faktur as nomor_faktur,
                    pb.tanggal,
                    COALESCE(s.nama_supplier, 'Supplier') as nama_pelanggan,
                    '-' as no_anggota,
                    COALESCE(s.telepon, '-') as nomor_telepon,
                    pb.total_bayar as total,
                    pb.metode_pembayaran,
                    0 as uang_dibayar,
                    0 as kembalian,
                    pt.nama_petugas as nama_kasir,
                    SUM(dp.jumlah) as jumlah_item
                FROM pembelian pb
                LEFT JOIN detail_pembelian dp ON pb.id_pembelian = dp.id_pembelian
                LEFT JOIN supplier s ON pb.id_supplier = s.id_supplier
                LEFT JOIN petugas pt ON pb.id_petugas = pt.id_petugas
                WHERE 1=1
            """
            
            params_pembelian = []
            
            if keyword:
                query_pembelian += " AND (pb.faktur LIKE %s OR s.nama_supplier LIKE %s)"
                search_pattern = f"%{keyword}%"
                params_pembelian.extend([search_pattern, search_pattern])
            
            if tanggal_mulai:
                query_pembelian += " AND DATE(pb.tanggal) >= %s"
                params_pembelian.append(tanggal_mulai)
            
            if tanggal_selesai:
                query_pembelian += " AND DATE(pb.tanggal) <= %s"
                params_pembelian.append(tanggal_selesai)
            
            query_pembelian += " GROUP BY pb.id_pembelian, pb.faktur, pb.tanggal, s.nama_supplier, s.telepon, pb.total_bayar, pb.metode_pembayaran, pt.nama_petugas ORDER BY pb.tanggal DESC LIMIT %s"
            params_pembelian.append(limit)
            
            cur.execute(query_pembelian, params_pembelian)
            struk_pembelian = cur.fetchall()
        else:
            struk_pembelian = []
        
        # Gabungkan hasil
        struk_list = list(struk_penjualan) + list(struk_pembelian)
        
        # Format data
        for struk in struk_list:
            # Format tanggal
            if isinstance(struk.get('tanggal'), datetime):
                struk['tanggal_formatted'] = struk['tanggal'].strftime('%d/%m/%Y %H:%M')
            else:
                struk['tanggal_formatted'] = str(struk.get('tanggal', '-'))
            
            # Format total
            if struk.get('total'):
                struk['total'] = float(struk['total'])
            else:
                struk['total'] = 0
            
            # Format uang dibayar dan kembalian
            struk['uang_dibayar'] = float(struk.get('uang_dibayar') or 0)
            struk['kembalian'] = float(struk.get('kembalian') or 0)
            
            # Format jumlah item - handle NULL dari SUM()
            struk['jumlah_item'] = int(struk.get('jumlah_item') or 0)
        
        # Urutkan berdasarkan tanggal (terbaru)
        struk_list.sort(key=lambda x: x.get('tanggal', ''), reverse=True)
        
        cur.close()
        conn.close()
        
        return jsonify({
            "error": False,
            "struks": struk_list,
            "total": len(struk_list),
            "penjualan_count": len(struk_penjualan),
            "pembelian_count": len(struk_pembelian)
        })
        
    except Exception as e:
        tb = traceback.format_exc()
        print(f"Error searching struk: {tb}")
        return jsonify({"error": True, "message": str(e), "trace": tb}), 500

@app.route("/struk/cetak-ulang/<string:tipe>/<string:nomor_faktur>")
@login_required
def cetak_struk_ulang(tipe, nomor_faktur):
    """Endpoint untuk mencetak ulang struk menggunakan template struk_58mm.html"""
    try:
        # Get data struk
        conn = get_db()
        cur = conn.cursor(dictionary=True)
        
        if tipe == 'penjualan':
            # Get header penjualan
            cur.execute("""
                SELECT 
                    p.*,
                    COALESCE(c.nama_customer, p.nama_pembeli, 'Customer') as nama_pelanggan,
                    COALESCE(c.telepon, p.nomor_telepon, '-') as telepon,
                    c.alamat,
                    pt.nama_petugas
                FROM penjualan p
                LEFT JOIN customer c ON p.no_anggota = c.no_anggota
                LEFT JOIN petugas pt ON p.id_petugas = pt.id_petugas
                WHERE p.faktur = %s
            """, (nomor_faktur,))
            
            header = cur.fetchone()
            
            if not header:
                cur.close()
                conn.close()
                return "Struk penjualan tidak ditemukan", 404
            
            # Get items
            cur.execute("""
                SELECT 
                    dp.*,
                    b.nama_barang,
                    b.kode_barang,
                    dp.harga_jual as harga,
                    dp.total as total_line
                FROM detail_penjualan dp
                LEFT JOIN barang b ON dp.kode_barang = b.kode_barang
                WHERE dp.faktur = %s
                ORDER BY dp.id_detail_penjualan
            """, (nomor_faktur,))
            
        else:  # pembelian
            # Get header pembelian
            cur.execute("""
                SELECT 
                    pb.*,
                    COALESCE(s.nama_supplier, 'Supplier') as nama_pelanggan,
                    COALESCE(s.telepon, '-') as telepon,
                    s.alamat,
                    pt.nama_petugas
                FROM pembelian pb
                LEFT JOIN supplier s ON pb.id_supplier = s.id_supplier
                LEFT JOIN petugas pt ON pb.id_petugas = pt.id_petugas
                WHERE pb.faktur = %s
            """, (nomor_faktur,))
            
            header = cur.fetchone()
            
            if not header:
                cur.close()
                conn.close()
                return "Struk pembelian tidak ditemukan", 404
            
            # Get items
            cur.execute("""
                SELECT 
                    dp.*,
                    b.nama_barang,
                    b.kode_barang,
                    dp.harga_beli as harga,
                    (dp.jumlah * dp.harga_beli) as subtotal
                FROM detail_pembelian dp
                LEFT JOIN barang b ON dp.kode_barang = b.kode_barang
                WHERE dp.faktur = %s
                ORDER BY dp.id_detail_pembelian
            """, (nomor_faktur,))
        
        items = cur.fetchall()
        cur.close()
        conn.close()
        
        # Format items untuk struk_58mm.html
        struk_items = []
        total_item_global = 0
        subtotal_sebelum_potongan = 0
        diskon_item = 0
        
        for item in items:
            kode = item.get('kode_barang', '-')
            nama = item.get('nama_barang', 'Barang')
            jumlah = int(item.get('jumlah') or 0)
            harga = int(item.get('harga') or 0)
            subtotal_raw = int(item.get('subtotal') or 0)
            line_total = int(item.get('total_line') or item.get('total') or 0)
            diskon_line = int(item.get('diskon') or 0)
            
            struk_items.append({
                "kode": kode,
                "nama": nama,
                "jumlah": jumlah,
                "harga": harga,
                "subtotal": line_total
            })
            
            total_item_global += jumlah
            subtotal_sebelum_potongan += subtotal_raw
            diskon_item += diskon_line
        
        # Hitung total
        if tipe == 'penjualan':
            total = int(header.get('total_harga') or 0)
            dibayar = int(header.get('uang_dibayar') or total)
            saldo = int(header.get('kembalian') or 0)
        else:
            total = int(header.get('total_bayar') or 0)
            dibayar = total
            saldo = 0

        voucher_diskon = 0
        total_potongan = 0
        if tipe == 'penjualan':
            total_setelah_diskon_item = max(0, subtotal_sebelum_potongan - diskon_item)
            voucher_diskon = max(0, total_setelah_diskon_item - total)
            total_potongan = diskon_item + voucher_diskon
        
        # Terbilang
        terbilang = angka_ke_terbilang(total).capitalize() + " Rupiah"
        
        # Format tanggal
        if isinstance(header.get('tanggal'), datetime):
            tanggal_str = header['tanggal'].strftime("%d/%m/%Y %H:%M:%S")
        else:
            tanggal_str = str(header.get('tanggal', '-'))
        
        # Tentukan nama berdasarkan tipe
        if tipe == 'pembelian':
            kepada_label = 'Supplier'
            nama_pelanggan = header.get('nama_pelanggan', 'Supplier')
        else:
            kepada_label = 'Customer'
            nama_pelanggan = header.get('nama_pelanggan', 'Customer')
        
        # Render struk_58mm.html
        return render_template("struk_58mm.html",
                              tipe=tipe,
                              nomor_faktur=nomor_faktur,
                              tanggal=tanggal_str,
                              kepada=nama_pelanggan,
                              up=header.get('telepon', '-'),
                              alamat=header.get('alamat', '-'),
                              pengiriman=header.get('metode_pembayaran', 'Tunai'),
                              metode_pembayaran=header.get('metode_pembayaran', 'Tunai'),  # PERBAIKAN: kirim metode pembayaran
                              nama_petugas=header.get('nama_petugas', session.get('nama_petugas')),
                              items=struk_items,
                              terbilang=terbilang,
                              total=total,
                              total_pajak=0,
                              biaya_kirim=0,
                              dibayar=dibayar,
                              saldo=saldo,
                              total_item_global=total_item_global,
                              subtotal_sebelum_potongan=subtotal_sebelum_potongan,
                              total_potongan=total_potongan,
                              total_diskon_item=diskon_item,
                              voucher_diskon=voucher_diskon,
                              interest_percent=None,
                              auto_print=True)
        
    except Exception as e:
        return f"Error: {str(e)}", 500


def _build_struk_context_for_print(tipe, nomor_faktur):
    """Bangun data struk untuk template batch print."""
    conn = get_db()
    cur = conn.cursor(dictionary=True)
    try:
        if tipe == 'penjualan':
            cur.execute("""
                SELECT 
                    p.*,
                    c.nama_customer,
                    COALESCE(c.telepon, p.nomor_telepon, '-') as telepon,
                    c.alamat,
                    pt.nama_petugas
                FROM penjualan p
                LEFT JOIN customer c ON p.no_anggota = c.no_anggota
                LEFT JOIN petugas pt ON p.id_petugas = pt.id_petugas
                WHERE p.faktur = %s
            """, (nomor_faktur,))
            header = cur.fetchone()
            if not header:
                return None

            cur.execute("""
                SELECT 
                    dp.*,
                    b.nama_barang,
                    b.kode_barang,
                    dp.harga_jual as harga,
                    dp.total as total_line
                FROM detail_penjualan dp
                LEFT JOIN barang b ON dp.kode_barang = b.kode_barang
                WHERE dp.faktur = %s
                ORDER BY dp.id_detail_penjualan
            """, (nomor_faktur,))
        else:
            cur.execute("""
                SELECT 
                    pb.*,
                    COALESCE(s.nama_supplier, 'Supplier') as nama_pelanggan,
                    COALESCE(s.telepon, '-') as telepon,
                    s.alamat,
                    pt.nama_petugas
                FROM pembelian pb
                LEFT JOIN supplier s ON pb.id_supplier = s.id_supplier
                LEFT JOIN petugas pt ON pb.id_petugas = pt.id_petugas
                WHERE pb.faktur = %s
            """, (nomor_faktur,))
            header = cur.fetchone()
            if not header:
                return None

            cur.execute("""
                SELECT 
                    dp.*,
                    b.nama_barang,
                    b.kode_barang,
                    dp.harga_beli as harga,
                    (dp.jumlah * dp.harga_beli) as subtotal
                FROM detail_pembelian dp
                LEFT JOIN barang b ON dp.kode_barang = b.kode_barang
                WHERE dp.faktur = %s
                ORDER BY dp.id_detail_pembelian
            """, (nomor_faktur,))

        items = cur.fetchall()

        struk_items = []
        total_item_global = 0
        subtotal_sebelum_potongan = 0
        diskon_item = 0
        for item in items:
            kode = item.get('kode_barang', '-')
            nama = item.get('nama_barang', 'Barang')
            jumlah = int(item.get('jumlah') or 0)
            harga = int(item.get('harga') or 0)
            subtotal_raw = int(item.get('subtotal') or 0)
            line_total = int(item.get('total_line') or item.get('total') or 0)
            diskon_line = int(item.get('diskon') or 0)
            struk_items.append({
                "kode": kode,
                "nama": nama,
                "jumlah": jumlah,
                "harga": harga,
                "subtotal": line_total
            })
            total_item_global += jumlah
            subtotal_sebelum_potongan += subtotal_raw
            diskon_item += diskon_line

        if tipe == 'penjualan':
            total = int(header.get('total_harga') or 0)
            dibayar = int(header.get('uang_dibayar') or total)
            saldo = int(header.get('kembalian') or 0)
        else:
            total = int(header.get('total_bayar') or 0)
            dibayar = total
            saldo = 0

        voucher_diskon = 0
        total_potongan = 0
        if tipe == 'penjualan':
            total_setelah_diskon_item = max(0, subtotal_sebelum_potongan - diskon_item)
            voucher_diskon = max(0, total_setelah_diskon_item - total)
            total_potongan = diskon_item + voucher_diskon

        terbilang = angka_ke_terbilang(total).capitalize() + " Rupiah"

        if isinstance(header.get('tanggal'), datetime):
            tanggal_str = header['tanggal'].strftime("%d/%m/%Y %H:%M:%S")
        else:
            tanggal_str = str(header.get('tanggal', '-'))

        if tipe == 'pembelian':
            nama_pelanggan = header.get('nama_pelanggan', 'Supplier')
        else:
            # Untuk penjualan: 
            # - Jika ada nama_customer (member), gunakan itu
            # - Jika tidak ada (non-member), tampilkan "PELANGGAN UMUM" di struk
            no_anggota = header.get('no_anggota', '')
            if no_anggota and no_anggota not in ['', '0000'] and header.get('nama_customer'):
                nama_pelanggan = header.get('nama_customer')
            else:
                nama_pelanggan = "PELANGGAN UMUM"

        return {
            "tipe": tipe,
            "nomor_faktur": nomor_faktur,
            "tanggal": tanggal_str,
            "kepada": nama_pelanggan,
            "nama_petugas": header.get('nama_petugas', session.get('nama_petugas')),
            "detail_items": struk_items,  # Ubah dari "items" ke "detail_items" untuk menghindari konflik dengan method .items()
            "terbilang": terbilang,
            "total": total,
            "dibayar": dibayar,
            "saldo": saldo,
            "metode_pembayaran": header.get('metode_pembayaran', 'Tunai'),  # PERBAIKAN: kirim metode pembayaran
            "total_item_global": total_item_global,
            "subtotal_sebelum_potongan": subtotal_sebelum_potongan,
            "total_potongan": total_potongan,
            "total_diskon_item": diskon_item,
            "voucher_diskon": voucher_diskon,
        }
    finally:
        cur.close()
        conn.close()


@app.route("/struk/cetak-ulang/batch", methods=["POST"])
@login_required
def cetak_struk_ulang_batch():
    """Cetak ulang banyak struk dalam 1 halaman (menghindari popup blocker)."""
    try:
        payload = request.get_json(silent=True) or {}
        items = payload.get('items') or []

        if not isinstance(items, list) or len(items) == 0:
            return "Tidak ada data struk", 400

        # Batasi agar tidak terlalu banyak (safety)
        if len(items) > 200:
            return "Terlalu banyak struk (maks 200)", 400

        struks = []
        for it in items:
            tipe = (it.get('tipe') or '').strip()
            nomor_faktur = (it.get('nomor_faktur') or '').strip()
            if tipe not in ('penjualan', 'pembelian') or not nomor_faktur:
                continue

            try:
                ctx = _build_struk_context_for_print(tipe, nomor_faktur)
                if ctx:
                    struks.append(ctx)
            except Exception:
                tb = traceback.format_exc()
                print(f"Error build struk batch: tipe={tipe}, faktur={nomor_faktur}\n{tb}")
                continue

        if not struks:
            return "Tidak ada struk valid", 400

        return render_template("struk_58mm_batch.html", struks=struks, auto_print=True)
    except Exception as e:
        tb = traceback.format_exc()
        print(f"Error cetak_struk_ulang_batch: {tb}")
        return f"Error: {str(e)}", 500

# ===============================
# ===== API KREDIT/PIUTANG ======
# ===============================

@app.route("/kredit")
@login_required
def halaman_kredit():
    """Halaman daftar kredit"""
    return render_template("daftar_kredit.html", nama_petugas=session.get('nama_petugas'))

@app.route("/api/kredit/list", methods=["GET"])
@login_required
def api_list_kredit():
    """Get daftar semua transaksi kredit"""
    try:
        conn = get_db()
        cur = conn.cursor(dictionary=True)
        
        # Filter berdasarkan status
        status = request.args.get('status', 'belum_lunas')  # belum_lunas, lunas, semua
        tanggal_mulai = request.args.get('tanggal_mulai')
        tanggal_selesai = request.args.get('tanggal_selesai')
        
        # Query untuk mengambil data kredit dari penjualan
        query = """
            SELECT 
                p.id_penjualan,
                p.faktur,
                p.tanggal,
                p.nama_pembeli,
                p.no_anggota,
                p.nomor_telepon,
                p.total_harga,
                p.metode_pembayaran,
                p.uang_dibayar,
                p.kembalian,
                (p.total_harga - COALESCE(p.uang_dibayar, 0)) as sisa_hutang,
                c.nama_customer,
                pt.nama_petugas,
                COALESCE(
                    (SELECT SUM(jumlah_bayar) FROM riwayat_pembayaran_kredit 
                     WHERE id_penjualan = p.id_penjualan), 0
                ) as total_dibayar
            FROM penjualan p
            LEFT JOIN customer c ON p.no_anggota = c.no_anggota
            LEFT JOIN petugas pt ON p.id_petugas = pt.id_petugas
            WHERE p.metode_pembayaran = 'Kredit'
        """
        
        params = []
        
        # Filter tanggal
        if tanggal_mulai:
            query += " AND DATE(p.tanggal) >= %s"
            params.append(tanggal_mulai)
        
        if tanggal_selesai:
            query += " AND DATE(p.tanggal) <= %s"
            params.append(tanggal_selesai)
        
        query += " ORDER BY p.tanggal DESC"
        
        cur.execute(query, params)
        kredits = cur.fetchall()
        
        # Hitung sisa hutang untuk setiap kredit
        result = []
        for kredit in kredits:
            total_harga = float(kredit['total_harga'])
            total_dibayar = float(kredit['total_dibayar'])
            sisa_hutang = total_harga - total_dibayar
            
            status_lunas = 'lunas' if sisa_hutang <= 0 else 'belum_lunas'
            
            # Filter berdasarkan status
            if status == 'semua' or status == status_lunas:
                result.append({
                    'id_penjualan': kredit['id_penjualan'],
                    'faktur': kredit['faktur'],
                    'tanggal': kredit['tanggal'].strftime('%Y-%m-%d %H:%M:%S'),
                    'nama_pembeli': kredit['nama_customer'] or kredit['nama_pembeli'],
                    'no_anggota': kredit['no_anggota'],
                    'nomor_telepon': kredit['nomor_telepon'],
                    'total_harga': total_harga,
                    'total_dibayar': total_dibayar,
                    'sisa_hutang': sisa_hutang,
                    'status': status_lunas,
                    'nama_petugas': kredit['nama_petugas']
                })
        
        cur.close()
        conn.close()
        
        return jsonify({
            'success': True,
            'data': result
        })
        
    except Exception as e:
        print(f"Error api_list_kredit: {e}")
        traceback.print_exc()
        return jsonify({
            'success': False,
            'message': str(e)
        }), 500

@app.route("/api/kredit/<int:id_penjualan>", methods=["GET"])
@login_required
def api_detail_kredit(id_penjualan):
    """Get detail kredit dan riwayat pembayaran"""
    try:
        conn = get_db()
        cur = conn.cursor(dictionary=True)
        
        # Ambil data penjualan
        cur.execute("""
            SELECT 
                p.*,
                c.nama_customer,
                c.alamat,
                pt.nama_petugas
            FROM penjualan p
            LEFT JOIN customer c ON p.no_anggota = c.no_anggota
            LEFT JOIN petugas pt ON p.id_petugas = pt.id_petugas
            WHERE p.id_penjualan = %s AND p.metode_pembayaran = 'Kredit'
        """, (id_penjualan,))
        
        penjualan = cur.fetchone()
        
        if not penjualan:
            return jsonify({
                'success': False,
                'message': 'Kredit tidak ditemukan'
            }), 404
        
        # Ambil detail barang
        # Gunakan LEFT JOIN berbasis kode_barang agar kompatibel dengan data migrasi
        # yang mungkin tidak memiliki id_detail terisi.
        cur.execute("""
            SELECT
                COALESCE(dp.kode_barang, b.kode_barang, '-') AS kode_barang,
                COALESCE(b.nama_barang, CONCAT('Barang ', COALESCE(dp.kode_barang, '-'))) AS nama_barang,
                COALESCE(dp.jumlah, 0) AS jumlah,
                COALESCE(dp.harga_jual, db.harga_jual, 0) AS harga_satuan,
                COALESCE(dp.diskon, 0) AS diskon,
                COALESCE(dp.subtotal, (COALESCE(dp.jumlah, 0) * COALESCE(dp.harga_jual, db.harga_jual, 0))) AS subtotal
            FROM detail_penjualan dp
            LEFT JOIN barang b ON dp.kode_barang = b.kode_barang
            LEFT JOIN detail_barang db ON dp.id_detail = db.id_detail
            WHERE dp.id_penjualan = %s
            ORDER BY dp.id_detail_penjualan ASC
        """, (id_penjualan,))
        
        items = cur.fetchall()
        
        # Ambil riwayat pembayaran
        cur.execute("""
            SELECT 
                rpk.id_riwayat as id_pembayaran_kredit,
                rpk.tanggal_bayar,
                rpk.jumlah_bayar,
                rpk.metode_pembayaran,
                rpk.keterangan,
                pt.nama_petugas
            FROM riwayat_pembayaran_kredit rpk
            LEFT JOIN petugas pt ON rpk.id_petugas = pt.id_petugas
            WHERE rpk.id_penjualan = %s
            ORDER BY rpk.tanggal_bayar DESC
        """, (id_penjualan,))
        
        pembayaran = cur.fetchall()
        pembayaran_valid = [
            p for p in pembayaran
            if (p.get('jumlah_bayar') or 0) > 0 or p.get('tanggal_bayar') is not None
        ]
        
        # Hitung total
        total_harga = float(penjualan['total_harga'])
        total_dibayar = sum([float(p.get('jumlah_bayar') or 0) for p in pembayaran_valid])
        sisa_hutang = total_harga - total_dibayar
        
        cur.close()
        conn.close()
        
        return jsonify({
            'success': True,
            'data': {
                'penjualan': {
                    'id_penjualan': penjualan['id_penjualan'],
                    'faktur': penjualan['faktur'],
                    'tanggal': penjualan['tanggal'].strftime('%Y-%m-%d %H:%M:%S'),
                    'nama_pembeli': penjualan['nama_customer'] or penjualan['nama_pembeli'],
                    'no_anggota': penjualan['no_anggota'],
                    'nomor_telepon': penjualan['nomor_telepon'],
                    'alamat': penjualan.get('alamat'),
                    'total_harga': total_harga,
                    'keterangan': penjualan.get('keterangan'),
                    'nama_petugas': penjualan['nama_petugas']
                },
                'items': [{
                    'kode_barang': item.get('kode_barang') or '-',
                    'nama_barang': item.get('nama_barang') or 'Barang',
                    'jumlah': float(item.get('jumlah') or 0),
                    'harga_satuan': float(item.get('harga_satuan') or 0),
                    'diskon': float(item.get('diskon') or 0),
                    'subtotal': float(item.get('subtotal') or 0)
                } for item in items],
                'pembayaran': [{
                    'id_pembayaran': p['id_pembayaran_kredit'],
                    'tanggal_bayar': p['tanggal_bayar'].strftime('%Y-%m-%d %H:%M:%S') if p.get('tanggal_bayar') else None,
                    'jumlah_bayar': float(p.get('jumlah_bayar') or 0),
                    'metode_pembayaran': p.get('metode_pembayaran') or 'Tunai',
                    'keterangan': p.get('keterangan'),
                    'nama_petugas': p.get('nama_petugas')
                } for p in pembayaran_valid],
                'ringkasan': {
                    'total_harga': total_harga,
                    'total_dibayar': total_dibayar,
                    'sisa_hutang': sisa_hutang,
                    'status': 'lunas' if sisa_hutang <= 0 else 'belum_lunas'
                }
            }
        })
        
    except Exception as e:
        print(f"Error api_detail_kredit: {e}")
        traceback.print_exc()
        return jsonify({
            'success': False,
            'message': str(e)
        }), 500

@app.route("/api/kredit/bayar", methods=["POST"])
@login_required
def api_bayar_kredit():
    """Proses pembayaran/pelunasan kredit"""
    try:
        data = request.get_json()
        
        id_penjualan = data.get('id_penjualan')
        jumlah_bayar = float(data.get('jumlah_bayar', 0))
        metode_pembayaran = data.get('metode_pembayaran', 'Tunai')
        keterangan = data.get('keterangan', '')
        
        if not id_penjualan or jumlah_bayar <= 0:
            return jsonify({
                'success': False,
                'message': 'Data pembayaran tidak valid'
            }), 400
        
        conn = get_db()
        cur = conn.cursor(dictionary=True)
        
        # Cek kredit
        cur.execute("""
            SELECT 
                p.id_penjualan,
                p.total_harga,
                pk.id_pembayaran_kredit,
                pk.lama_angsuran,
                pk.bunga_kredit,
                pk.jumlah_angsuran,
                COALESCE(
                    (SELECT SUM(jumlah_bayar) FROM riwayat_pembayaran_kredit 
                     WHERE id_penjualan = p.id_penjualan), 0
                ) as total_dibayar,
                COALESCE(
                    (SELECT COUNT(*) FROM riwayat_pembayaran_kredit 
                     WHERE id_penjualan = p.id_penjualan), 0
                ) as jumlah_angsuran_dibayar
            FROM penjualan p
            LEFT JOIN pembayaran_kredit pk ON p.id_penjualan = pk.id_penjualan
            WHERE p.id_penjualan = %s AND p.metode_pembayaran = 'Kredit'
        """, (id_penjualan,))
        
        kredit = cur.fetchone()
        
        if not kredit:
            cur.close()
            conn.close()
            return jsonify({
                'success': False,
                'message': 'Kredit tidak ditemukan'
            }), 404
        
        total_harga = float(kredit['total_harga'])
        total_dibayar = float(kredit['total_dibayar'])
        jumlah_angsuran_dibayar = int(kredit.get('jumlah_angsuran_dibayar') or 0)
        id_pembayaran_kredit = kredit.get('id_pembayaran_kredit')
        sisa_hutang = total_harga - total_dibayar
        
        # Validasi jumlah bayar tidak melebihi sisa hutang
        if jumlah_bayar > sisa_hutang:
            cur.close()
            conn.close()
            return jsonify({
                'success': False,
                'message': f'Jumlah pembayaran (Rp {jumlah_bayar:,.0f}) melebihi sisa hutang (Rp {sisa_hutang:,.0f})'
            }), 400
        
        # Pastikan header kredit tersedia
        if not id_pembayaran_kredit:
            status_awal = 'lunas' if sisa_hutang <= 0 else 'belum lunas'
            cur.execute("""
                INSERT INTO pembayaran_kredit
                (id_penjualan, lama_angsuran, bunga_kredit, jumlah_angsuran,
                 jumlah_angsuran_dibayar, total_dibayar, jumlah_bayar,
                 sisa_hutang, status_lunas, tanggal_jatuh_tempo,
                 tanggal_bayar, metode_pembayaran, keterangan, id_petugas)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """, (
                id_penjualan,
                1,
                0,
                0,
                jumlah_angsuran_dibayar,
                total_dibayar,
                0,
                sisa_hutang,
                status_awal,
                None,
                None,
                'Kredit',
                keterangan or None,
                session.get('user_id')
            ))
            id_pembayaran_kredit = cur.lastrowid

        # Insert riwayat pembayaran
        angsuran_ke = jumlah_angsuran_dibayar + 1
        cur.execute("""
            INSERT INTO riwayat_pembayaran_kredit
            (id_pembayaran_kredit, id_penjualan, angsuran_ke, jumlah_bayar,
             tanggal_bayar, metode_pembayaran, keterangan, id_petugas)
            VALUES (%s, %s, %s, %s, NOW(), %s, %s, %s)
        """, (
            id_pembayaran_kredit,
            id_penjualan,
            angsuran_ke,
            jumlah_bayar,
            metode_pembayaran,
            keterangan,
            session.get('user_id')
        ))
        
        id_pembayaran = cur.lastrowid
        
        # Update sisa hutang baru
        total_dibayar_baru = total_dibayar + jumlah_bayar
        sisa_hutang_baru = total_harga - total_dibayar_baru
        status_lunas = 'lunas' if sisa_hutang_baru <= 0 else 'belum lunas'

        cur.execute("""
            UPDATE pembayaran_kredit
            SET total_dibayar = %s,
                sisa_hutang = %s,
                jumlah_angsuran_dibayar = %s,
                status_lunas = %s,
                jumlah_bayar = %s,
                tanggal_bayar = NOW(),
                metode_pembayaran = %s,
                keterangan = %s,
                id_petugas = %s
            WHERE id_pembayaran_kredit = %s
        """, (
            total_dibayar_baru,
            sisa_hutang_baru,
            jumlah_angsuran_dibayar + 1,
            status_lunas,
            jumlah_bayar,
            metode_pembayaran,
            keterangan,
            session.get('user_id'),
            id_pembayaran_kredit
        ))
        
        # Jika lunas, update status di penjualan (optional)
        if sisa_hutang_baru <= 0:
            cur.execute("""
                UPDATE penjualan 
                SET keterangan = CONCAT(COALESCE(keterangan, ''), ' - LUNAS')
                WHERE id_penjualan = %s
            """, (id_penjualan,))
        
        conn.commit()
        cur.close()
        conn.close()
        
        return jsonify({
            'success': True,
            'message': 'Pembayaran berhasil dicatat',
            'data': {
                'id_pembayaran': id_pembayaran,
                'jumlah_bayar': jumlah_bayar,
                'sisa_hutang': sisa_hutang_baru,
                'status': 'lunas' if sisa_hutang_baru <= 0 else 'belum_lunas'
            }
        })
        
    except Exception as e:
        print(f"Error api_bayar_kredit: {e}")
        traceback.print_exc()
        return jsonify({
            'success': False,
            'message': str(e)
        }), 500

@app.route("/api/kredit/hapus-pembayaran/<int:id_pembayaran>", methods=["DELETE"])
@login_required
def api_hapus_pembayaran_kredit(id_pembayaran):
    """Hapus riwayat pembayaran kredit"""
    try:
        conn = get_db()
        cur = conn.cursor(dictionary=True)
        
        # Cek pembayaran
        cur.execute("""
            SELECT 
                rpk.id_riwayat,
                rpk.id_penjualan,
                rpk.id_pembayaran_kredit
            FROM riwayat_pembayaran_kredit rpk
            WHERE rpk.id_riwayat = %s
        """, (id_pembayaran,))
        
        pembayaran = cur.fetchone()
        
        if not pembayaran:
            cur.close()
            conn.close()
            return jsonify({
                'success': False,
                'message': 'Pembayaran tidak ditemukan'
            }), 404
        
        id_penjualan = pembayaran['id_penjualan']
        id_pembayaran_kredit = pembayaran.get('id_pembayaran_kredit')
        
        # Hapus pembayaran
        cur.execute("DELETE FROM riwayat_pembayaran_kredit WHERE id_riwayat = %s", (id_pembayaran,))
        
        # Rehitung ringkasan pembayaran
        cur.execute("""
            SELECT 
                p.total_harga,
                COALESCE((SELECT SUM(jumlah_bayar) FROM riwayat_pembayaran_kredit WHERE id_penjualan = %s), 0) as total_dibayar,
                COALESCE((SELECT COUNT(*) FROM riwayat_pembayaran_kredit WHERE id_penjualan = %s), 0) as jumlah_angsuran_dibayar
            FROM penjualan p
            WHERE p.id_penjualan = %s
        """, (id_penjualan, id_penjualan, id_penjualan))
        
        ringkasan = cur.fetchone() or {}
        total_harga = float(ringkasan.get('total_harga') or 0)
        total_dibayar = float(ringkasan.get('total_dibayar') or 0)
        jumlah_angsuran_dibayar = int(ringkasan.get('jumlah_angsuran_dibayar') or 0)
        sisa_hutang = total_harga - total_dibayar
        status_lunas = 'lunas' if sisa_hutang <= 0 else 'belum lunas'
        
        # Ambil pembayaran terakhir untuk sinkronisasi header
        cur.execute("""
            SELECT jumlah_bayar, tanggal_bayar, metode_pembayaran, keterangan, id_petugas
            FROM riwayat_pembayaran_kredit
            WHERE id_penjualan = %s
            ORDER BY tanggal_bayar DESC
            LIMIT 1
        """, (id_penjualan,))
        
        terakhir = cur.fetchone()
        if terakhir:
            jumlah_bayar_terakhir = float(terakhir.get('jumlah_bayar') or 0)
            tanggal_bayar_terakhir = terakhir.get('tanggal_bayar')
            metode_terakhir = terakhir.get('metode_pembayaran')
            keterangan_terakhir = terakhir.get('keterangan')
            id_petugas_terakhir = terakhir.get('id_petugas')
        else:
            jumlah_bayar_terakhir = 0
            tanggal_bayar_terakhir = None
            metode_terakhir = 'Tunai'
            keterangan_terakhir = None
            id_petugas_terakhir = None
        
        if id_pembayaran_kredit:
            cur.execute("""
                UPDATE pembayaran_kredit
                SET total_dibayar = %s,
                    sisa_hutang = %s,
                    jumlah_angsuran_dibayar = %s,
                    status_lunas = %s,
                    jumlah_bayar = %s,
                    tanggal_bayar = %s,
                    metode_pembayaran = %s,
                    keterangan = %s,
                    id_petugas = %s
                WHERE id_pembayaran_kredit = %s
            """, (
                total_dibayar,
                sisa_hutang,
                jumlah_angsuran_dibayar,
                status_lunas,
                jumlah_bayar_terakhir,
                tanggal_bayar_terakhir,
                metode_terakhir,
                keterangan_terakhir,
                id_petugas_terakhir,
                id_pembayaran_kredit
            ))
        
        conn.commit()
        cur.close()
        conn.close()
        
        return jsonify({
            'success': True,
            'message': 'Pembayaran berhasil dihapus'
        })
        
    except Exception as e:
        print(f"Error api_hapus_pembayaran_kredit: {e}")
        traceback.print_exc()
        return jsonify({
            'success': False,
            'message': str(e)
        }), 500
        
if __name__ == "__main__":
    app.run(host='0.0.0.0', port=5001)