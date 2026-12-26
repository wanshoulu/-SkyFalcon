# ADR-001：消息骨干选 EMQX（MQTT 5.0）

- 状态：Accepted（M0）
- 背景：端云消息骨干需要：低延迟发布订阅、QoS 保障、海量传感器连接、边缘侧轻客户端、TLS 双向认证、规则引擎（后续 eKuiper 联动）。
- 候选：EMQX（Apache 2.0，MQTT 5.0 完整实现，单机百万连接，自带 dashboard）；Mosquitto（轻量但集群/规则弱）；Zenoh（延迟更低但生态早期，无 MQTT 兼容层之外的运维工具链）；Kafka（吞吐强但边缘端重、非传感器友好）。
- 决策：EMQX 为 M1+ 骨干。备选 mosquitto 仅为 compose 兼容 fallback（profile 隔离），Zenoh 列为 M4+ 再评估（若野外低带宽链路成为瓶颈）。
- 后果：+ 云边统一 broker 心智、后续规则引擎/桥接生态顺手；− 多一个有状态服务（单机 compose 内运维可接受）。
