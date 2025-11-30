import sys
import json
import random
import time
import hashlib
import threading
import warnings
from paho.mqtt import client as mqtt_client

# Filtra warnings da biblioteca Paho MQTT (cosmético)
warnings.filterwarnings("ignore")

# ==========================================
# CONFIGURAÇÕES GERAIS
# ==========================================
BROKER = 'localhost'
PORT = 1883
TOPIC_PREFIX = "sd"

# ==========================================
# FUNÇÕES AUXILIARES DE DISPLAY (TABELAS)
# ==========================================
def print_transaction_table(role_name, transactions):
    """
    Imprime a tabela de transações exigida no PDF para Controlador e Minerador.
    Campos: TransactionID | Challenge | Solution | Winner
    """
    print("\n" + "="*80)
    print(f"{f'TABELA DE TRANSAÇÕES ({role_name})':^80}")
    print("="*80)
    print(f"{'TxID':<6} | {'Challenge':<10} | {'Winner (ClientID)':<20} | {'Solution'}")
    print("-" * 80)
    
    # Ordena por ID para mostrar bonitinho
    ids = sorted(transactions.keys())
    # Mostra apenas as últimas 10 para não poluir infinitamente
    display_ids = ids[-10:] if len(ids) > 0 else []
    
    if not display_ids:
        print(f"{'Aguardando dados...':^80}")
    
    for i in display_ids:
        t = transactions[i]
        # Trata valores nulos/iniciais
        winner_str = str(t['Winner']) if t['Winner'] != -1 else "PENDENTE (-1)"
        sol_str = t['Solution'] if t['Solution'] else "---"
        # Encurta solução se for muito longa visualmente
        if len(sol_str) > 30: sol_str = sol_str[:27] + "..."
        
        print(f"{i:<6} | {t['Challenge']:<10} | {winner_str:<20} | {sol_str}")
    print("="*80 + "\n")

def print_election_table(votes, winner_id):
    """
    Imprime a tabela de Votação exigida.
    Campos: Eleitor (ClientID) | Voto (VoteID) | Votou em (Candidato)
    """
    print("\n" + "*"*60)
    print(f"{'TABELA DE APURAÇÃO DA ELEIÇÃO':^60}")
    print("*"*60)
    print(f"{'Eleitor (ClientID)':<20} | {'(VoteID)':<15} | {'Votou p/ Controlador'}")
    print("-" * 60)
    
    sorted_votes = sorted(votes.items(), key=lambda x: x[1], reverse=True)
    
    for client_id, vote_weight in sorted_votes:
        # Na lógica Bully/Peso, todos acabam "votando" no vencedor (maior peso)
        print(f"{client_id:<20} | {vote_weight:<15} | {winner_id}")
    print("*"*60 + "\n")


# ==========================================
# CLASSE CONTROLADOR
# ==========================================
class Controller:
    def __init__(self, client, topic_prefix="sd"):
        self.client = client
        self.topic_prefix = topic_prefix
        # REQUISITO: Tabela com TransactionID, Challenge, Solution, Winner
        self.transactions = {} 
        self.current_tx_id = -1
        self.running = True

    def start(self):
        print(f"\n[Controller] 👑 CONTROLADOR ATIVO. Iniciando Controlador...")
        
        # REQUISITO: Assinar sd/solution
        # Espera JSON: {ClientID, TransactionID, Solution}
        self.client.subscribe(f"{self.topic_prefix}/solution")
        
        time.sleep(2)
        self.create_new_challenge(0)

    def stop(self):
        self.running = False

    def create_new_challenge(self, tx_id):
        self.current_tx_id = tx_id
        # REQUISITO: Challenge [1..20]
        difficulty = random.randint(1, 20) 
        
        # Registra na tabela (Winner -1 = Pendente)
        self.transactions[tx_id] = {
            "Challenge": difficulty,
            "Solution": None,
            "Winner": -1 
        }
        
        # Mostra tabela atualizada
        print_transaction_table("CONTROLADOR", self.transactions)

        # REQUISITO: Publicar em sd/challenge (JSON)
        payload = {
            "TransactionID": tx_id, 
            "Challenge": difficulty
        }
        print(f"[Controller] >>> Publicando Desafio #{tx_id}...")
        self.client.publish(f"{self.topic_prefix}/challenge", json.dumps(payload))

    def handle_solution(self, payload_dict):
        try:
            # REQUISITO: Ler dados ClientID, TransactionID, Solution
            tx_id = payload_dict.get("TransactionID")
            client_id = payload_dict.get("ClientID")
            solution = payload_dict.get("Solution")

            # Valida se a transação existe e está pendente
            if tx_id in self.transactions and self.transactions[tx_id]["Winner"] == -1:
                expected_diff = self.transactions[tx_id]["Challenge"]
                
                if self.validate_solution(solution, expected_diff):
                    print(f"[Controller] ✅ Solução VÁLIDA recebida de Node-{client_id}!")
                    
                    # Atualiza tabela
                    self.transactions[tx_id]["Solution"] = solution
                    self.transactions[tx_id]["Winner"] = client_id
                    
                    print_transaction_table("CONTROLADOR", self.transactions)
                    
                    # REQUISITO: Publicar sd/result (Result != 0 para sucesso)
                    result_payload = {
                        "ClientID": client_id, 
                        "TransactionID": tx_id,
                        "Solution": solution, 
                        "Result": 1 
                    }
                    self.client.publish(f"{self.topic_prefix}/result", json.dumps(result_payload))
                    
                    # Gera próximo desafio
                    time.sleep(4)
                    self.create_new_challenge(tx_id + 1)
                else:
                    # Se inválido, Result = 0 (Opcional publicar falha, mas diretriz pede Result=0 se inválido)
                    print(f"[Controller] ❌ Solução INVÁLIDA de Node-{client_id}")
                    result_payload = {
                        "ClientID": client_id, 
                        "TransactionID": tx_id,
                        "Solution": solution, 
                        "Result": 0
                    }
                    self.client.publish(f"{self.topic_prefix}/result", json.dumps(result_payload))

        except Exception as e:
            print(f"[Controller] Erro no processamento: {e}")

    def validate_solution(self, solution_str, difficulty):
        sha1 = hashlib.sha1(solution_str.encode('utf-8')).hexdigest()
        binary_hash = bin(int(sha1, 16))[2:].zfill(160)
        return binary_hash.startswith('0' * difficulty)


# ==========================================
# CLASSE MINERADOR
# ==========================================
class Miner:
    def __init__(self, client, my_id, topic_prefix="sd"):
        self.client = client
        self.my_id = my_id
        self.topic_prefix = topic_prefix
        
        # REQUISITO: Tabela igual a do controlador
        self.transactions = {} 
        
        self.current_tx_id = -1
        self.current_difficulty = 0
        self.stop_mining_flag = False
        self.thread = None

    def start(self):
        print(f"[Miner {self.my_id}] ⛏️ Minerador Ativo. Tabela vazia. Bloqueado aguardando desafios...")
        
        # REQUISITO: Assinar sd/challenge e sd/result
        self.client.subscribe(f"{self.topic_prefix}/challenge")
        self.client.subscribe(f"{self.topic_prefix}/result")

    def handle_challenge(self, payload_dict):
        # REQUISITO: Recebe TransactionID e Challenge
        tx_id = payload_dict.get("TransactionID")
        difficulty = payload_dict.get("Challenge")
        
        print(f"\n[Miner {self.my_id}] 📩 Recebi Desafio #{tx_id} (Dificuldade {difficulty}).")
        
        # REQUISITO: Atualizar tabela local
        self.transactions[tx_id] = {
            "Challenge": difficulty,
            "Solution": None,
            "Winner": -1
        }
        
        self.current_tx_id = tx_id
        self.current_difficulty = difficulty
        
        # Mostra a tabela antes de começar a minerar
        print_transaction_table("MINERADOR", self.transactions)
        
        # Desbloqueia a mineração
        self.stop_mining_flag = True
        if self.thread and self.thread.is_alive():
            self.thread.join()
        
        self.stop_mining_flag = False
        self.thread = threading.Thread(target=self.mine_loop)
        self.thread.start()

    def handle_result(self, payload_dict):
        # REQUISITO: Recebe Result, ClientID, TransactionID, Solution
        result_code = payload_dict.get("Result")
        tx_id = payload_dict.get("TransactionID")
        winner_id = payload_dict.get("ClientID")
        solution = payload_dict.get("Solution")
        
        # Se for um resultado válido (Sucesso)
        if result_code != 0:
            # Atualiza tabela local
            if tx_id in self.transactions:
                self.transactions[tx_id]["Winner"] = winner_id
                self.transactions[tx_id]["Solution"] = solution
            
            # Se for a transação atual, para de minerar
            if tx_id == self.current_tx_id:
                if winner_id == self.my_id:
                    print(f"[Miner {self.my_id}] 🏆 EU VENCI a Tx-{tx_id}!")
                else:
                    print(f"[Miner {self.my_id}] Oponente (Node-{winner_id}) venceu a Tx-{tx_id}. Parando.")
                
                self.stop_mining_flag = True
                print_transaction_table("MINERADOR", self.transactions)

    def mine_loop(self):
        nonce = 0
        random_prefix = random.randint(0, 999999) 
        
        print(f"[Miner {self.my_id}] 🔨 Iniciando busca por força bruta (SHA-1)...")
        
        while not self.stop_mining_flag:
            candidate = f"SOL-{self.my_id}-{random_prefix}-{nonce}"
            sha1 = hashlib.sha1(candidate.encode('utf-8')).hexdigest()
            binary_hash = bin(int(sha1, 16))[2:].zfill(160)
            
            if binary_hash.startswith('0' * self.current_difficulty):
                print(f"[Miner {self.my_id}] 💎 ENCONTREI SOLUÇÃO! nonce={nonce}")
                
                # REQUISITO: Enviar ClientID, TransactionID, Solution
                payload = {
                    "ClientID": self.my_id,
                    "TransactionID": self.current_tx_id,
                    "Solution": candidate
                }
                self.client.publish(f"{self.topic_prefix}/solution", json.dumps(payload))
                self.stop_mining_flag = True
                return
            
            nonce += 1
            # Pausa minúscula para permitir I/O da thread principal
            if nonce % 10000 == 0:
                time.sleep(0.0001)


# ==========================================
# NÓ P2P PRINCIPAL (ELEIÇÃO + ORQUESTRAÇÃO)
# ==========================================
class P2PNode:
    def __init__(self, num_participants):
        self.n = num_participants
        self.client_id = random.randint(1, 65535)
        self.client = self.connect_mqtt()
        
        self.state = "INIT"
        self.participants_init = set()
        
        # REQUISITO: Tabela de votação (Quem -> Qual Peso)
        self.votes = {} 
        
        self.role = None
        self.controller_instance = None
        self.miner_instance = None

    def connect_mqtt(self):
        client_id_str = f"Node-{self.client_id}-{random.randint(0,9999)}"
        # Tenta compatibilidade com Paho MQTT v1 e v2
        try:
            client = mqtt_client.Client(mqtt_client.CallbackAPIVersion.VERSION1, client_id_str)
        except AttributeError:
            client = mqtt_client.Client(client_id_str)
        
        client.on_connect = self.on_connect
        client.on_message = self.on_message
        client.connect(BROKER, PORT)
        return client

    def on_connect(self, client, userdata, flags, rc):
        if rc == 0:
            print(f"--- CONECTADO: Node-{self.client_id} ---")
            client.subscribe(f"{TOPIC_PREFIX}/init")
            client.subscribe(f"{TOPIC_PREFIX}/election")
        else:
            print("Erro de conexão MQTT:", rc)

    def on_message(self, client, userdata, msg):
        try:
            payload = json.loads(msg.payload.decode())
            topic = msg.topic

            if topic == f"{TOPIC_PREFIX}/init":
                self.handle_init_msg(payload)
            elif topic == f"{TOPIC_PREFIX}/election":
                self.handle_election_msg(payload)
            
            # Encaminha mensagens de fase operacional para o objeto correto
            elif self.state == "CHALLENGE":
                if self.role == "CONTROLLER" and self.controller_instance:
                    if "solution" in topic: self.controller_instance.handle_solution(payload)
                elif self.role == "MINER" and self.miner_instance:
                    if "challenge" in topic: self.miner_instance.handle_challenge(payload)
                    elif "result" in topic: self.miner_instance.handle_result(payload)
        except:
            pass

    # --- FASE 1: INIT ---
    def run_init_phase(self):
        print(f"\n>>> [INIT] Buscando {self.n} participantes...")
        self.state = "INIT"
        self.participants_init.add(self.client_id)
        
        last_log_time = time.time()
        last_count = 0
        
        # Bloqueia até encontrar todos
        while len(self.participants_init) < self.n:
            msg = {"ClientID": self.client_id}
            self.client.publish(f"{TOPIC_PREFIX}/init", json.dumps(msg))
            
            # Logs de progresso
            if len(self.participants_init) > last_count:
                print(f"    [+] Nó encontrado! Total: {len(self.participants_init)}/{self.n}")
                last_count = len(self.participants_init)
                last_log_time = time.time()
            
            if time.time() - last_log_time > 5.0:
                print(f"    [...] Aguardando... ({int(time.time() - last_log_time)}s)")
                last_log_time = time.time() # reset log timer (mas não count)

            time.sleep(0.5)
        
        print(f">>> [INIT] Grupo completo! Sincronizando...")
        for _ in range(5):
            self.client.publish(f"{TOPIC_PREFIX}/init", json.dumps({"ClientID": self.client_id}))
            time.sleep(0.1)

        self.run_election_phase()

    def handle_init_msg(self, payload):
        other_id = payload.get("ClientID")
        if other_id: self.participants_init.add(other_id)

    # --- FASE 2: ELEIÇÃO ---
    def run_election_phase(self):
        print("\n>>> [ELECTION] Iniciando votação...")
        self.state = "ELECTION"
        
        my_vote_id = random.randint(1, 65535)
        self.votes[self.client_id] = my_vote_id
        
        last_count = 0
        
        # Bloqueia até ter votos de todos
        while len(self.votes) < self.n:
            msg = {"ClientID": self.client_id, "VoteID": my_vote_id}
            self.client.publish(f"{TOPIC_PREFIX}/election", json.dumps(msg))
            
            if len(self.votes) > last_count:
                print(f"    [+] Voto registrado! Urna: {len(self.votes)}/{self.n}")
                last_count = len(self.votes)
            
            time.sleep(0.5)

        print(">>> [ELECTION] Urna fechada! Confirmando consistência...")
        for _ in range(6):
            msg = {"ClientID": self.client_id, "VoteID": my_vote_id}
            self.client.publish(f"{TOPIC_PREFIX}/election", json.dumps(msg))
            time.sleep(0.2)

        self.determine_leader()

    def handle_election_msg(self, payload):
        c_id = payload.get("ClientID")
        v_id = payload.get("VoteID")
        if c_id and v_id: 
            self.votes[c_id] = v_id

    def determine_leader(self):
        # Lógica de desempate: Maior VoteID, depois Maior ClientID
        sorted_votes = sorted(self.votes.items(), key=lambda item: (item[1], item[0]), reverse=True)
        leader_id = sorted_votes[0][0]
        
        # REQUISITO: Tabela da Votação
        print_election_table(self.votes, leader_id)
        
        print(f"    RESULTADO FINAL: CONTROLADOR é Node-{leader_id}")
        
        self.state = "CHALLENGE"
        
        if leader_id == self.client_id:
            self.role = "CONTROLLER"
            self.controller_instance = Controller(self.client, TOPIC_PREFIX)
            self.controller_instance.start()
        else:
            self.role = "MINER"
            self.miner_instance = Miner(self.client, self.client_id, TOPIC_PREFIX)
            self.miner_instance.start()
        
        self.run_running_phase()

    def run_running_phase(self):
        try:
            while True: time.sleep(1)
        except KeyboardInterrupt:
            sys.exit(0)

# ==========================================
# MAIN
# ==========================================
if __name__ == "__main__":
    if len(sys.argv) != 2:
        print("Uso: python main.py <numero_participantes>")
        sys.exit(1)
    
    try:
        n = int(sys.argv[1])
        # Inicia Nó
        node = P2PNode(n)
        node.client.loop_start() 
        time.sleep(0.5)
        node.run_init_phase()
    except ValueError:
        print("Erro: O argumento deve ser um número inteiro.")