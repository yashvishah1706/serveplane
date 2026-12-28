"""After `tofu apply`, reads the platform back through the AWS API and checks its security settings.
    AWS_ENDPOINT=https://localhost:5556 python infra/terraform/tests/check_deployed.py uat 123456789012"""
import json, os, sys, warnings
import boto3
warnings.filterwarnings("ignore")
env, account = sys.argv[1], sys.argv[2]
kw = {"endpoint_url": os.environ["AWS_ENDPOINT"], "verify": False} if os.environ.get("AWS_ENDPOINT") else {}
eks, iam, s3, ecr, ec2 = (boto3.client(s, **kw) for s in ("eks", "iam", "s3", "ecr", "ec2"))
name, fails = f"serveplane-{env}", 0


def check(ok, msg):
    global fails
    print(("ok   " if ok else "FAIL ") + msg); fails += not ok


c = eks.describe_cluster(name=name)["cluster"]
vpc = c["resourcesVpcConfig"]
check(vpc["endpointPrivateAccess"] and not vpc["endpointPublicAccess"], "cluster API is private only")
check(c["encryptionConfig"][0]["resources"] == ["secrets"] and c["encryptionConfig"][0]["provider"]["keyArn"], "Kubernetes secrets encrypted with the platform key")
check(all(l["enabled"] for l in c["logging"]["clusterLogging"] if l["types"]) and
      {t for l in c["logging"]["clusterLogging"] if l["enabled"] for t in l["types"]} >= {"api", "audit", "authenticator"}, "control-plane audit logs on")
ng = eks.describe_nodegroup(clusterName=name, nodegroupName="serving")["nodegroup"]
check(ng["scalingConfig"]["minSize"] >= 2, f"at least 2 serving nodes ({ng['scalingConfig']})")
subnets = ec2.describe_subnets(SubnetIds=ng["subnets"])["Subnets"]
check(not any(s.get("MapPublicIpOnLaunch") for s in subnets), "nodes get no public IP addresses")

trust = iam.get_role(RoleName=f"{name}-serving-pod")["Role"]["AssumeRolePolicyDocument"]
trust = json.loads(trust) if isinstance(trust, str) else trust
cond = trust["Statement"][0]["Condition"]["StringEquals"]
check(any(v == "system:serviceaccount:serveplane:serveplane" for k, v in cond.items() if k.endswith(":sub")),
      "only the serveplane service account can take the serving role")
pol = iam.get_role_policy(RoleName=f"{name}-serving-pod", PolicyName=f"{name}-serving-least-privilege")["PolicyDocument"]
pol = json.loads(pol) if isinstance(pol, str) else pol
acts = sorted(a for st in pol["Statement"] for a in ([st["Action"]] if isinstance(st["Action"], str) else st["Action"]))
res = [r for st in pol["Statement"] for r in ([st["Resource"]] if isinstance(st["Resource"], str) else st["Resource"])]
check(not any("*" in a for a in acts), f"serving pod allowed {len(acts)} named actions: {', '.join(acts)}")
check(all(r != "*" for r in res) and sum("foundation-model/" in r for r in res) == 1, "every permission names a resource; exactly one LLM")
check(not any(a.startswith(("iam:", "s3:Delete", "eks:", "kms:Create", "kms:Schedule")) for a in acts), "pod cannot change access, delete models or touch the cluster")

bucket = f"{name}-models-{account}"
enc = s3.get_bucket_encryption(Bucket=bucket)["ServerSideEncryptionConfiguration"]["Rules"][0]["ApplyServerSideEncryptionByDefault"]
check(enc["SSEAlgorithm"] == "aws:kms", "model bucket encrypted with the platform key")
check(all(s3.get_public_access_block(Bucket=bucket)["PublicAccessBlockConfiguration"].values()), "model bucket blocks all public access")
check(s3.get_bucket_versioning(Bucket=bucket).get("Status") == "Enabled", "model bucket versioned")
repo = ecr.describe_repositories(repositoryNames=[name])["repositories"][0]
check(repo["imageTagMutability"] == "IMMUTABLE" and repo["imageScanningConfiguration"]["scanOnPush"], "images scanned on push, tags cannot be overwritten")
print(f"\n{'all checks passed' if not fails else f'{fails} checks failed'}")
sys.exit(1 if fails else 0)
