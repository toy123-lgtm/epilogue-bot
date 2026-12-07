#!/usr/bin/env bash
# 오라클 Cloud Shell에서 실행: Always Free VM(Ampere A1 1코어/6GB, 실패 시 E2.1.Micro) 생성
# 유료 모양(shape)은 쓰지 않음. 같은 이름 자원이 있으면 재사용.
set -euo pipefail
T=${OCI_TENANCY:?}
cd ~
AD=$(oci iam availability-domain list -c "$T" --query 'data[0].name' --raw-output)
VCN=$(oci network vcn list -c "$T" --display-name epilogue-vcn --query 'data[0].id' --raw-output 2>/dev/null || true)
if [ -z "$VCN" ] || [ "$VCN" = "None" ]; then
  VCN=$(oci network vcn create -c "$T" --cidr-block 10.0.0.0/16 --display-name epilogue-vcn \
        --wait-for-state AVAILABLE --query data.id --raw-output)
  IGW=$(oci network internet-gateway create -c "$T" --vcn-id "$VCN" --is-enabled true \
        --display-name epilogue-igw --wait-for-state AVAILABLE --query data.id --raw-output)
  RT=$(oci network vcn get --vcn-id "$VCN" --query 'data."default-route-table-id"' --raw-output)
  oci network route-table update --rt-id "$RT" --force \
    --route-rules "[{\"destination\":\"0.0.0.0/0\",\"networkEntityId\":\"$IGW\"}]" >/dev/null
fi
SUB=$(oci network subnet list -c "$T" --vcn-id "$VCN" --display-name epilogue-subnet --query 'data[0].id' --raw-output 2>/dev/null || true)
if [ -z "$SUB" ] || [ "$SUB" = "None" ]; then
  SUB=$(oci network subnet create -c "$T" --vcn-id "$VCN" --cidr-block 10.0.0.0/24 \
        --display-name epilogue-subnet --wait-for-state AVAILABLE --query data.id --raw-output)
fi
[ -f ~/.ssh/epilogue ] || ssh-keygen -q -t rsa -b 4096 -N "" -f ~/.ssh/epilogue
curl -fsSL https://raw.githubusercontent.com/toy123-lgtm/epilogue-bot/server-live-buttons/deploy/cloud-init.sh -o ~/epilogue-init.sh

launch() { # shape image-shape-filter shape-config
  IMG=$(oci compute image list -c "$T" --operating-system "Canonical Ubuntu" --operating-system-version "24.04" \
        --shape "$1" --sort-by TIMECREATED --sort-order DESC --query 'data[0].id' --raw-output)
  oci compute instance launch -c "$T" --availability-domain "$AD" --shape "$1" ${2:+--shape-config "$2"} \
    --image-id "$IMG" --subnet-id "$SUB" --assign-public-ip true --display-name epilogue-bot \
    --ssh-authorized-keys-file ~/.ssh/epilogue.pub --user-data-file ~/epilogue-init.sh \
    --wait-for-state RUNNING --query 'data.id' --raw-output
}
ID=$(launch VM.Standard.A1.Flex '{"ocpus":1,"memoryInGBs":6}' || true)
if [ -z "$ID" ]; then
  echo "A1 용량 부족 → E2.1.Micro(무료)로 재시도"
  ID=$(launch VM.Standard.E2.1.Micro "")
fi
IP=$(oci compute instance list-vnics --instance-id "$ID" --query 'data[0]."public-ip"' --raw-output)
echo "$IP" > ~/epilogue-ip
echo "EPILOGUE_DONE id=$ID ip=$IP"
