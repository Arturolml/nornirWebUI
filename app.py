import streamlit as st
import yaml
import os
import ipaddress
import subprocess
import pandas as pd
from nornir import InitNornir
from nornir_netmiko.tasks import netmiko_send_command, netmiko_send_config
from netmiko import ConnectHandler
try:
    from tacacs_plus.client import TACACSClient
except ImportError:
    TACACSClient = None

# Configuración básica de la página
st.set_page_config(page_title="Nornir WebUI", page_icon="🚀", layout="wide")

# Inicializar variables de sesión si no existen
if "logged_in" not in st.session_state:
    st.session_state["logged_in"] = False
if "tacacs_user" not in st.session_state:
    st.session_state["tacacs_user"] = ""
if "tacacs_pass" not in st.session_state:
    st.session_state["tacacs_pass"] = ""

# Lógica de Login (Estricto TACACS)
if not st.session_state["logged_in"]:
    st.title("🔒 Acceso a Plataforma de Red")
    st.markdown("Por favor, inicia sesión con tus credenciales TACACS.")
    
    with st.form("login_form"):
        st.info("Ingresa los datos de tu servidor TACACS para validar tus credenciales.")
        tacacs_ip = st.text_input("IP del Servidor TACACS")
        tacacs_secret = st.text_input("Llave Secreta (Shared Secret)", type="password")
        st.write("---")
        username = st.text_input("Usuario TACACS")
        password = st.text_input("Contraseña TACACS", type="password")
        submit = st.form_submit_button("Autenticar e Ingresar")
        
        if submit:
            if not TACACSClient:
                st.error("Error: La librería 'tacacs_plus' no está instalada. ¡Debes reconstruir tu contenedor Docker!")
            elif username and password and tacacs_ip and tacacs_secret:
                with st.spinner("Autenticando contra servidor TACACS..."):
                    try:
                        cli = TACACSClient(tacacs_ip, 49, tacacs_secret, timeout=5)
                        auth = cli.authenticate(username, password)
                        if auth.valid:
                            st.session_state["tacacs_user"] = username
                            st.session_state["tacacs_pass"] = password
                            st.session_state["logged_in"] = True
                            st.rerun()
                        else:
                            st.error("Autenticación fallida. Usuario o contraseña incorrectos.")
                    except Exception as e:
                        st.error(f"Error de conexión con el servidor TACACS en {tacacs_ip}: {e}")
            else:
                st.error("Por favor completa todos los campos obligatorios.")
    st.stop() # Detiene la ejecución del resto del código si no está logueado

# ==================== CÓDIGO PRINCIPAL ====================

st.title("🚀 Plataforma de Automatización de Red con Nornir")
st.markdown("Configura tu inventario y ejecuta comandos en los equipos.")
st.caption(f"Conectado como: **{st.session_state['tacacs_user']}**")

if st.button("Cerrar Sesión"):
    st.session_state["logged_in"] = False
    st.session_state["tacacs_user"] = ""
    st.session_state["tacacs_pass"] = ""
    st.rerun()

HOSTS_FILE = "inventory/hosts.yaml"
GROUPS_FILE = "inventory/groups.yaml"

def load_yaml(filepath):
    if os.path.exists(filepath):
        with open(filepath, "r") as f:
            data = yaml.safe_load(f)
            return data if data else {}
    return {}

def save_yaml(data, filepath):
    with open(filepath, "w") as f:
        yaml.dump(data, f, default_flow_style=False)

def inject_credentials(nr_object):
    """Inyecta las credenciales de la sesión en todos los hosts del inventario de Nornir."""
    for host in nr_object.inventory.hosts.values():
        host.username = st.session_state["tacacs_user"]
        host.password = st.session_state["tacacs_pass"]
    return nr_object

def check_ping(ip):
    """Hace un ping rápido a la IP para verificar conectividad (Linux)."""
    try:
        # -c 1 = un solo paquete, -W 1 = timeout de 1 segundo
        result = subprocess.run(["ping", "-c", "1", "-W", "1", ip], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        return result.returncode == 0
    except Exception:
        return False

def parse_nornir_error(task_res):
    """Convierte un traceback crudo de Nornir en un mensaje amigable."""
    exc = str(task_res.exception) if getattr(task_res, 'exception', None) else str(task_res.result)
    
    if "NetmikoAuthenticationException" in exc or "Login failed" in exc or "Authentication" in exc:
        return "❌ Usuario o contraseña incorrecta, o el switch denegó el acceso (Fallo de Autenticación)."
    elif "NetmikoTimeoutException" in exc or "Timeout" in exc:
        return "⏳ El equipo no respondió a tiempo (Timeout). El puerto SSH/Telnet podría estar cerrado."
    elif "ConnectionRefusedError" in exc:
        return "🚫 Conexión rechazada. El servicio SSH/Telnet podría estar deshabilitado en el equipo."
    else:
        # Si es un error desconocido, intentamos extraer solo la última línea para no ensuciar la pantalla
        last_line = exc.strip().split('\n')[-1]
        return f"⚠️ Error inesperado: {last_line}"

def render_device_selector(hosts_dict, groups_dict, key_prefix):
    """Renderiza el grid de selección interactivo con checkboxes."""
    if not hosts_dict:
        st.warning("No hay dispositivos en el inventario.")
        return []

    # Selector de Grupo para filtrar
    grupos_opciones = ["Todos"] + list(groups_dict.keys())
    filtro_grupo = st.selectbox("Filtrar por Grupo:", options=grupos_opciones, key=f"{key_prefix}_group_filter")

    # Preparar datos para el DataFrame
    datos = []
    for hname, hdata in hosts_dict.items():
        hgroups = hdata.get("groups", [])
        grupo_principal = hgroups[0] if hgroups else ""
        
        # Aplicar filtro visual
        if filtro_grupo != "Todos" and filtro_grupo not in hgroups:
            continue
            
        datos.append({
            "Seleccionar": False,
            "Hostname": hname,
            "IP": hdata.get("hostname", ""),
            "Plataforma": hdata.get("platform", ""),
            "Modelo": hdata.get("data", {}).get("modelo", "N/A"),
            "Grupo": grupo_principal
        })
        
    if not datos:
        st.info("No hay equipos que coincidan con el filtro.")
        return []

    df = pd.DataFrame(datos)
    
    st.markdown("Selecciona los equipos de la tabla (haz clic en la columna 'Seleccionar' para marcar/desmarcar todos):")
    # Data editor de Streamlit
    edited_df = st.data_editor(
        df,
        hide_index=True,
        use_container_width=True,
        column_config={
            "Seleccionar": st.column_config.CheckboxColumn("☑️ Seleccionar", required=True)
        },
        key=f"{key_prefix}_grid"
    )
    
    # Obtener los nombres de los equipos seleccionados
    seleccionados = edited_df[edited_df["Seleccionar"]]["Hostname"].tolist()
    return seleccionados

tab1, tab2, tab3, tab4 = st.tabs(["⚙️ Configuración (Inventario)", "📊 Monitoreo (Show)", "🔧 Despliegue (Config)", "💻 CLI Interactivo"])

with tab1:
    st.header("Gestión de Inventario")
    st.info("Tus credenciales de inicio de sesión se usarán de forma segura para las conexiones.")
    
    col1, col2 = st.columns([1, 1])
    
    with col1:
        st.subheader("Gestionar Dispositivos")
        
        hosts_existentes = list(load_yaml(HOSTS_FILE).keys())
        accion = st.radio("Acción", ["Añadir Nuevo", "Añadir Múltiples (Subred)", "Editar Existente", "Eliminar Existente"], horizontal=True)
        
        if accion == "Eliminar Existente":
            if not hosts_existentes:
                st.warning("No hay dispositivos para eliminar.")
            else:
                host_a_eliminar = st.selectbox("Selecciona el dispositivo a eliminar", hosts_existentes)
                if st.button("Eliminar Dispositivo", type="primary"):
                    hosts = load_yaml(HOSTS_FILE)
                    if host_a_eliminar in hosts:
                        del hosts[host_a_eliminar]
                        save_yaml(hosts, HOSTS_FILE)
                        st.success(f"Dispositivo {host_a_eliminar} eliminado exitosamente.")
                        st.rerun()
        else:
            default_hostname = ""
            default_ip = ""
            default_platform = "cisco_ios"
            default_protocol = "SSH"
            default_group = ""
            default_model = ""

            if accion == "Editar Existente":
                if not hosts_existentes:
                    st.warning("No hay dispositivos para editar.")
                else:
                    host_editar = st.selectbox("Selecciona el dispositivo a editar", hosts_existentes)
                    hosts = load_yaml(HOSTS_FILE)
                    data = hosts.get(host_editar, {})
                    default_hostname = host_editar
                    default_ip = data.get("hostname", "")
                    
                    plat = data.get("platform", "cisco_ios")
                    if plat.endswith("_telnet"):
                        default_protocol = "Telnet"
                        default_platform = plat.replace("_telnet", "")
                    else:
                        default_protocol = "SSH"
                        default_platform = plat
                    
                    groups = data.get("groups", [])
                    default_group = groups[0] if groups else ""
                    default_model = data.get("data", {}).get("modelo", "")

            if accion == "Añadir Nuevo" or (accion == "Editar Existente" and hosts_existentes):
                with st.form("host_form", clear_on_submit=(accion == "Añadir Nuevo")):
                    hostname = st.text_input("Hostname (Identificador único)", value=default_hostname, disabled=(accion == "Editar Existente"))
                    ip = st.text_input("Dirección IP", value=default_ip)
                    
                    platforms = ["cisco_ios", "arista_eos", "juniper_junos", "fortinet", "linux"]
                    try:
                        plat_idx = platforms.index(default_platform)
                    except ValueError:
                        plat_idx = 0
                    platform = st.selectbox("Plataforma", platforms, index=plat_idx)
                    
                    protocol = st.radio("Protocolo de Conexión", ["SSH", "Telnet"], index=0 if default_protocol=="SSH" else 1, horizontal=True)
                    group = st.text_input("Grupo (Opcional, ej. 'routers', 'switches')", value=default_group)
                    modelo = st.text_input("Modelo de equipo (Ej. Cisco Catalyst 2960, etc.)", value=default_model)
                    
                    submitted = st.form_submit_button("Guardar Dispositivo")
                    
                    if submitted:
                        if not hostname or not ip:
                            st.error("Hostname y Dirección IP son requeridos.")
                        else:
                            hosts = load_yaml(HOSTS_FILE)
                            groups_dict = load_yaml(GROUPS_FILE)
                            
                            final_platform = platform
                            if protocol == "Telnet":
                                final_platform = f"{platform}_telnet"
                                
                            hosts[hostname] = {
                                "hostname": ip,
                                "platform": final_platform
                            }
                            if protocol == "Telnet":
                                hosts[hostname]["port"] = 23
                                
                            if group:
                                group_clean = group.strip().lower().replace(" ", "_")
                                hosts[hostname]["groups"] = [group_clean]
                                if group_clean not in groups_dict:
                                    groups_dict[group_clean] = {} 
                                    save_yaml(groups_dict, GROUPS_FILE)
                            
                            if modelo.strip():
                                hosts[hostname]["data"] = {"modelo": modelo.strip()}
                                    
                            save_yaml(hosts, HOSTS_FILE)
                            st.success(f"Dispositivo {hostname} guardado exitosamente.")
            
            elif accion == "Añadir Múltiples (Subred)":
                with st.form("bulk_add_form", clear_on_submit=True):
                    st.info("Añade un rango o subred de equipos rápidamente. A todos se les asignará la misma plataforma, grupo y modelo.")
                    rango_ip = st.text_input("Subred o Lista (Ej. 192.168.1.0/24  o  10.1.1.1, 10.1.1.2)")
                    
                    prefix_name = st.text_input("Prefijo para Hostname (Ej. 'sw_')", value="host_")
                    
                    platform = st.selectbox("Plataforma", ["cisco_ios", "arista_eos", "juniper_junos", "fortinet", "linux"])
                    protocol = st.radio("Protocolo de Conexión", ["SSH", "Telnet"], horizontal=True)
                    group = st.text_input("Grupo (Opcional, ej. 'routers', 'switches')")
                    modelo = st.text_input("Modelo de equipo (Ej. Cisco Catalyst 2960)")
                    
                    submitted = st.form_submit_button("Guardar Múltiples Dispositivos")
                    
                    if submitted:
                        if not rango_ip:
                            st.error("El campo de Subred/Lista es requerido.")
                        else:
                            ips_to_add = []
                            try:
                                if "/" in rango_ip:
                                    network = ipaddress.ip_network(rango_ip.strip(), strict=False)
                                    for ip in network.hosts():
                                        ips_to_add.append(str(ip))
                                elif "," in rango_ip:
                                    ips_to_add = [ip.strip() for ip in rango_ip.split(",") if ip.strip()]
                                else:
                                    ips_to_add.append(rango_ip.strip())
                                    
                                hosts = load_yaml(HOSTS_FILE)
                                groups_dict = load_yaml(GROUPS_FILE)
                                
                                final_platform = platform
                                if protocol == "Telnet":
                                    final_platform = f"{platform}_telnet"
                                    
                                count = 0
                                for ip in ips_to_add:
                                    ip_sane = ip.replace(".", "_")
                                    hostname = f"{prefix_name}{ip_sane}"
                                    
                                    hosts[hostname] = {
                                        "hostname": ip,
                                        "platform": final_platform
                                    }
                                    if protocol == "Telnet":
                                        hosts[hostname]["port"] = 23
                                        
                                    if group:
                                        group_clean = group.strip().lower().replace(" ", "_")
                                        hosts[hostname]["groups"] = [group_clean]
                                        if group_clean not in groups_dict:
                                            groups_dict[group_clean] = {} 
                                            save_yaml(groups_dict, GROUPS_FILE)
                                            
                                    if modelo.strip():
                                        hosts[hostname]["data"] = {"modelo": modelo.strip()}
                                        
                                    count += 1
                                
                                save_yaml(hosts, HOSTS_FILE)
                                st.success(f"¡Se agregaron {count} dispositivos exitosamente!")
                            except ValueError as e:
                                st.error(f"Formato de red inválido: {e}")
                    
    with col2:
        st.subheader("Inventario Actual")
        hosts = load_yaml(HOSTS_FILE)
        if hosts:
            st.json(hosts)
        else:
            st.info("El inventario está vacío.")

with tab2:
    st.header("Monitoreo (Comandos de Lectura)")
    hosts = load_yaml(HOSTS_FILE)
    groups = load_yaml(GROUPS_FILE)
    
    if hosts:
        selected_hosts = render_device_selector(hosts, groups, "mon")
        
        with st.form("monitor_form"):
            comando = st.text_input("Comando a enviar (Ej. show ip int brief):", value="show ip int brief")
            run_button = st.form_submit_button("Ejecutar Comando")
            
            if run_button:
                if not comando:
                    st.error("Por favor, ingresa un comando.")
                elif not selected_hosts:
                    st.warning("Debes seleccionar al menos un equipo de la tabla.")
                else:
                    st.info(f"Equipos seleccionados: {', '.join(selected_hosts)}")
                    with st.spinner("Realizando validaciones y ejecutando comando..."):
                        # Fase de Ping
                        hosts_to_skip = []
                        hosts_to_run = []
                        for h in selected_hosts:
                            ip = hosts[h]["hostname"]
                            if check_ping(ip):
                                hosts_to_run.append(h)
                            else:
                                hosts_to_skip.append(h)
                        
                        if hosts_to_skip:
                            st.error(f"🔴 Fallo Ping (Ignorados): {', '.join(hosts_to_skip)}")
                            
                        if hosts_to_run:
                            st.success(f"🟢 Ping Exitoso: {', '.join(hosts_to_run)}")
                            try:
                                nr = InitNornir(config_file="inventory/config.yaml")
                                nr = inject_credentials(nr)
                                target = nr.filter(filter_func=lambda h: h.name in hosts_to_run)
                                
                                result = target.run(task=netmiko_send_command, command_string=comando)
                                
                                st.write("---")
                                st.subheader("📊 Resultados de Ejecución")
                                for host_name, multi_result in result.items():
                                    task_result = multi_result[0]
                                    with st.expander(f"Resultado de {host_name}", expanded=True):
                                        if task_result.failed:
                                            st.error(parse_nornir_error(task_result))
                                        else:
                                            st.code(task_result.result, language="text")
                            except Exception as e:
                                st.error(f"Error general en Nornir: {e}")

with tab3:
    st.header("Despliegue de Configuraciones (TACACS, OSPF, etc.)")
    st.warning("⚠️ Cuidado: Estos comandos alterarán la configuración running de los equipos seleccionados.")
    hosts = load_yaml(HOSTS_FILE)
    groups = load_yaml(GROUPS_FILE)
    
    if hosts:
        selected_hosts_cfg = render_device_selector(hosts, groups, "cfg")
        
        with st.form("config_form"):
            st.markdown("Escribe tu configuración a continuación. Ingresa un comando por línea.")
            config_commands = st.text_area("Comandos de Configuración:", height=150, 
                                           placeholder="tacacs-server host 10.0.0.5\ntacacs-server key mikey\naaa new-model\n...")
            
            run_cfg_button = st.form_submit_button("¡Ejecutar Configuración!")
            
            if run_cfg_button:
                if not config_commands.strip():
                    st.error("El área de configuración no puede estar vacía.")
                elif not selected_hosts_cfg:
                    st.warning("Debes seleccionar explícitamente al menos un equipo de la tabla para desplegar configuraciones.")
                else:
                    st.info(f"Equipos seleccionados: {', '.join(selected_hosts_cfg)}")
                    with st.spinner("Realizando validaciones y desplegando configuración..."):
                        # Fase de Ping
                        hosts_to_skip = []
                        hosts_to_run = []
                        for h in selected_hosts_cfg:
                            ip = hosts[h]["hostname"]
                            if check_ping(ip):
                                hosts_to_run.append(h)
                            else:
                                hosts_to_skip.append(h)
                        
                        if hosts_to_skip:
                            st.error(f"🔴 Fallo Ping (Ignorados): {', '.join(hosts_to_skip)}")
                            
                        if hosts_to_run:
                            st.success(f"🟢 Ping Exitoso: {', '.join(hosts_to_run)}")
                            try:
                                commands_list = [cmd.strip() for cmd in config_commands.split('\n') if cmd.strip()]
                                
                                nr = InitNornir(config_file="inventory/config.yaml")
                                nr = inject_credentials(nr)
                                target = nr.filter(filter_func=lambda h: h.name in hosts_to_run)
                                
                                result = target.run(task=netmiko_send_config, config_commands=commands_list)
                                
                                st.write("---")
                                st.subheader("🚀 Resultados del Despliegue")
                                for host_name, multi_result in result.items():
                                    task_result = multi_result[0]
                                    with st.expander(f"Log de despliegue en {host_name}", expanded=True):
                                        if task_result.failed:
                                            st.error(parse_nornir_error(task_result))
                                        else:
                                            st.code(task_result.result, language="text")
                            except Exception as e:
                                st.error(f"Error general en Nornir: {e}")

with tab4:
    st.header("CLI Interactivo (Terminal Web)")
    st.markdown("Mantén una sesión SSH/Telnet abierta con un equipo para ejecutar comandos de forma interactiva (ej. `conf t`).")
    
    hosts = load_yaml(HOSTS_FILE)
    if hosts:
        if "cli_conn" not in st.session_state:
            st.session_state.cli_conn = None
        if "cli_host" not in st.session_state:
            st.session_state.cli_host = None
        if "cli_output" not in st.session_state:
            st.session_state.cli_output = ""
            
        col_sel, col_conn = st.columns([3, 1])
        with col_sel:
            selected_cli_host = st.selectbox("Selecciona un equipo:", list(hosts.keys()), key="cli_host_select")
        
        with col_conn:
            st.write("")
            st.write("")
            if st.session_state.cli_conn is None:
                if st.button("Conectar al Equipo"):
                    with st.spinner(f"Conectando a {selected_cli_host}..."):
                        host_data = hosts[selected_cli_host]
                        try:
                            # netmiko requiere 'device_type'
                            device_type = host_data.get("platform", "cisco_ios")
                            net_connect = ConnectHandler(
                                device_type=device_type,
                                host=host_data["hostname"],
                                username=st.session_state["tacacs_user"],
                                password=st.session_state["tacacs_pass"],
                                port=host_data.get("port", 22)
                            )
                            st.session_state.cli_conn = net_connect
                            st.session_state.cli_host = selected_cli_host
                            st.session_state.cli_output = f"--- Sesión iniciada con {selected_cli_host} ---\n"
                            try:
                                prompt = net_connect.find_prompt()
                            except:
                                prompt = "> "
                            st.session_state.cli_output += prompt
                            st.rerun()
                        except Exception as e:
                            st.error(f"Fallo de conexión: {e}")
            else:
                if st.button("Desconectar", type="primary"):
                    try:
                        st.session_state.cli_conn.disconnect()
                    except:
                        pass
                    st.session_state.cli_conn = None
                    st.session_state.cli_host = None
                    st.rerun()
                    
        if st.session_state.cli_conn is not None:
            st.success(f"🟢 Conectado a: **{st.session_state.cli_host}**")
            
            # Mostramos el output de la consola
            st.text_area("Consola:", value=st.session_state.cli_output, height=400, disabled=True, key="cli_console_area")
            
            with st.form("cli_form", clear_on_submit=True):
                col_cmd, col_send = st.columns([4, 1])
                with col_cmd:
                    cmd_to_send = st.text_input("Comando:")
                with col_send:
                    st.write("")
                    st.write("")
                    send_btn = st.form_submit_button("Enviar Comando")
                    
                if send_btn and cmd_to_send:
                    # Añadimos el comando tipeado al output
                    st.session_state.cli_output += f" {cmd_to_send}\n"
                    try:
                        # send_command_timing es interactivo y no requiere prompts específicos siempre
                        out = st.session_state.cli_conn.send_command_timing(cmd_to_send)
                        st.session_state.cli_output += out
                        if not out.endswith("\n"):
                            st.session_state.cli_output += "\n"
                        try:
                            prompt = st.session_state.cli_conn.find_prompt()
                        except:
                            prompt = ">"
                        st.session_state.cli_output += prompt
                    except Exception as e:
                        st.session_state.cli_output += f"\nError: {e}\n"
                        # En caso de error crítico que cierre la conexión
                        try:
                            st.session_state.cli_conn.find_prompt()
                        except:
                            st.session_state.cli_conn = None
                            
                    st.rerun()
    else:
        st.info("No hay equipos en el inventario.")
